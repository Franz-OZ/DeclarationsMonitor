"""Copies political donations from the State Audit Office (monitoring.sao.ge) into Postgres.

  python sync/donations.py update           import new and corrected donations, if any (scheduled nightly)
  python sync/donations.py update --fewer   the same, but accept a year that lost many donations

The site gives donations no id and has no list of changes. So every year is read in full (one request a month),
compared with the database, and replaced whole only if something differs. Donors keep their ids.
"""
import sys
import time
from calendar import monthrange
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.ssl_ import create_urllib3_context

from sync import ON_GITHUB, START, WAITS, connect, squash

URL = "https://monitoring.sao.ge/ka/donations"
PAGE = 1000   # the most the site shows at once; no month comes close
PAUSE = 0.5   # seconds between requests; this is a public service
COLUMNS = [("politician.name", "politician.name"), ("date", "date"), ("donor.person_name", "donor.name"),
           ("donor.person_id", "donor.number"), ("verified_amount", "verified_amount"),
           ("donor.legal_form", "donor.legal_form"), ("form_id", "form_id"), ("donor.person_surname", "donor.name"),
           ("donor.legal_name", "donor.name"), ("donor.legal_id", "donor.number")]


class Portal(HTTPAdapter):
    """The portal leaves out the certificate that links its own to a trusted root, so it is supplied here.
    The connection is still fully checked. If the portal changes issuer, or in November 2027, this needs a new file."""

    def init_poolmanager(self, *args, **kwargs):
        context = create_urllib3_context()
        context.load_verify_locations(Path(__file__).with_name("thawte-tls-rsa-ca-g1.pem"))
        super().init_poolmanager(*args, ssl_context=context, **kwargs)


session = requests.Session()
session.mount("https://monitoring.sao.ge/", Portal())
session.headers.update({"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})


def ask(first, last, length):
    """(donations between two dates, how many the site has)."""
    params = {"draw": 1, "start": 0, "length": length, "order[0][column]": 1, "order[0][dir]": "desc",
              "search[value]": "", "l": 0, "from": first, "to": last}
    for i, (name, data) in enumerate(COLUMNS):
        params |= {f"columns[{i}][name]": name, f"columns[{i}][data]": data, f"columns[{i}][search][value]": "",
                   f"columns[{i}][searchable]": "true", f"columns[{i}][orderable]": "true"}
    for wait in (*WAITS, None):
        try:
            r = session.get(URL, params=params, timeout=60)
            r.raise_for_status()
            found = r.json()
            time.sleep(PAUSE)
            return found["data"], found["recordsFiltered"]
        except (requests.RequestException, ValueError, KeyError) as e:
            if wait is None or isinstance(e, requests.exceptions.SSLError):
                raise
            time.sleep(wait)


def read_year(year):
    rows = []
    for month in range(1, 13):
        first, last = date(year, month, 1), date(year, month, monthrange(year, month)[1])
        if first > date.today():
            break
        found, total = ask(first, last, PAGE)
        for r in found:
            on = datetime.strptime(r["date"], "%d/%m/%Y").date()
            if not first <= on <= last:
                raise ValueError(f"asked for {first:%Y-%m}, got {on}")
            kind = squash(r["form_id"]).split(" - ", 1)[-1]  # "#10 - ..." is the number of the form
            rows.append((squash(r["donor"]["number"]), squash(r["donor"]["name"]), squash(r["donor"]["legal_form"]),
                         squash(r["politician"]["name"]), on, Decimal(r["amount"]), kind))
        if len(found) != total:
            raise ValueError(f"{first:%Y-%m}: {len(found)} donations read, the site has {total}")
    return rows


def store(conn, year, rows):
    """Replaces one year in one transaction."""
    with conn.transaction(), conn.cursor() as cur:
        newest = {r[0]: r for r in sorted(rows, key=lambda r: r[4])}  # the spelling used last
        cur.executemany(
            "insert into app.donor (number, name, legal_form) values (%s, %s, %s) on conflict (number) do nothing",
            [r[:3] for r in newest.values()])
        cur.execute("insert into app.party (name) select unnest(%s::text[]) on conflict do nothing",
                    (sorted({r[3] for r in rows}),))
        donors = dict(cur.execute("select number, id from app.donor where number = any(%s)", (list(newest),)).fetchall())
        parties = dict(cur.execute("select name, id from app.party").fetchall())
        cur.execute("delete from app.donation where donated_on >= %s and donated_on < %s", (date(year, 1, 1), date(year + 1, 1, 1)))
        with cur.copy("copy app.donation (donor_id, donor_name, party_id, donated_on, amount, kind) from stdin") as c:
            for number, name, _, party, on, amount, kind in rows:
                c.write_row((donors[number], name, parties[party], on, amount, kind))
        cur.execute("update app.donor d set name = x.donor_name from (select distinct on (donor_id) donor_id, donor_name "
                    "from app.donation order by donor_id, donated_on desc, id) x where x.donor_id = d.id and d.name <> x.donor_name")


def stored(conn, first, last):
    """The donations in the database between two dates, in the same form as read_year gives them."""
    return conn.execute(
        "select r.number, d.donor_name, p.name, d.donated_on, d.amount, d.kind from app.donation d join app.donor r on r.id = d.donor_id "
        "join app.party p on p.id = d.party_id where d.donated_on between %s and %s", (first, last)).fetchall()


def update(fewer):
    problems = []
    for year in range(START.year, date.today().year + 1):
        # Reading takes a while, so connect only afterwards.
        try:
            rows = read_year(year)
        except (requests.RequestException, ValueError, KeyError) as e:
            problems.append(f"{year}: not read, {type(e).__name__}: {e}"[:300])
            continue
        with connect() as conn:
            before = Counter(stored(conn, date(year, 1, 1), date(year, 12, 31)))
            now = Counter((number, name, party, on, amount, kind) for number, name, _, party, on, amount, kind in rows)
            if now == before:
                print(f"{year}: no change, {len(rows)} donations", flush=True)
            elif len(rows) < 0.9 * before.total() and not fewer:
                # More likely a fault on the site than real, so keep what we have until someone looks.
                problems.append(f"{year}: the site shows {len(rows)} donations and we have {before.total()}. Nothing was changed.")
            else:
                store(conn, year, rows)
                print(f"{year}: {(now - before).total()} added, {(before - now).total()} removed, {len(rows)} now", flush=True)
    return problems


def main():
    if sys.argv[1:2] != ["update"] or sys.argv[2:] not in ([], ["--fewer"]):
        sys.exit(__doc__)
    try:
        problems = update("--fewer" in sys.argv)
    except psycopg.Error as e:
        if ON_GITHUB:  # the full message can quote a donor's personal number, and these logs are public
            sys.exit(f"Database error: {type(e).__name__}")
        raise
    if problems:
        sys.exit("\n".join(problems))


if __name__ == "__main__":
    main()
