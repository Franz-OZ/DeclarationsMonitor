"""Copies asset declarations from declaration.sao.ge into Postgres.

  python sync/sync.py year 2026          load every declaration of a year (safe to rerun)
  python sync/sync.py update             import what is new on the site, if anything (scheduled nightly)
  python sync/sync.py update --full      the same, but read the site's whole list (happens by itself on Sundays)
  python sync/sync.py import FILE.json   load declarations saved from the API
  python sync/sync.py check              compare the tables with the stored JSON
"""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import psycopg
import requests
from psycopg.types.json import Jsonb

SITE = "https://declaration.sao.ge"
WAITS = 5, 15, 45, 90  # seconds before each new attempt when the site does not answer
WORKERS = 3          # parallel requests; keep low, this is a public service
BATCH = 50           # declarations per database transaction
START = date(2023, 1, 1)  # earlier declarations use another format and are out of scope
LOCK_KEY = 72616301
ON_GITHUB = "GITHUB_ACTIONS" in os.environ

_local = threading.local()


# ---------- source ----------

def get(path, params):
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    for wait in (*WAITS, None):
        try:
            r = _local.session.get(SITE + path, params=params, timeout=60)
            r.raise_for_status()
            return r
        except requests.RequestException:
            if wait is None:
                raise
            time.sleep(wait)


def squash(s):
    return " ".join((s or "").split())


def list_page(page, year=None):
    """One page of the site's list: ([(id, name, submitted_on)], last page, total found)."""
    text = get("/Home/DeclarationList",
               {"isOpenFormat": "True", "YearSelectedValues": year, "page": page}).text
    rows = []
    try:
        for block in text.split('class="declaration1"')[1:]:
            rows.append((int(re.search(r"DownloadPdf/(\d+)", block)[1]),
                         squash(html.unescape(re.search(r"<h3>(.*?)</h3>", block, re.S)[1])),
                         to_date(re.search(r"\d\d\.\d\d\.\d{4}", block)[0])))
        last = max([int(n) for n in re.findall(r"changePage\((\d+), \d+\)", text)] + [page])
        total = int(re.search(r"DeclarationCountDiv\D+(\d+)", text)[1])
    except TypeError:
        raise ValueError(f"page {page} of the site's list cannot be read: its layout may have changed") from None
    # An unreadable list must never pass for "nothing new".
    if page == 1 and year is None and not rows:
        raise ValueError("the site's list came back empty")
    return rows, last, total


def list_year(year):
    """{id: name} for a year."""
    rows, last, _ = list_page(1, year)
    with ThreadPoolExecutor(WORKERS) as pool:
        for more, _, _ in pool.map(lambda p: list_page(p, year), range(2, last + 1)):
            rows += more
    return {i: name for i, name, submitted in rows if submitted >= START}


def find_new(known, expected):
    """[(id, name, submitted_on)] on the site but not in `known`, reading from the newest page.

    The list is only roughly newest first (some entries sit 60 days out of place), so this
    reads on until it has found as many as `expected` and then a stretch with nothing new.
    expected=None reads everything since START."""
    found, page = {}, 1
    with ThreadPoolExecutor(WORKERS) as pool:
        while True:
            pages = list(pool.map(list_page, range(page, page + WORKERS)))
            rows = [row for listed, _, _ in pages for row in listed]
            fresh = {row[0]: row for row in rows if row[0] not in known and row[2] >= START}
            settled = not fresh.keys() - found.keys()
            found.update(fresh)
            page += WORKERS
            if (expected is not None and len(found) >= expected and settled
                    or page > pages[0][1] or all(row[2] < START for row in rows)):
                return list(found.values())


def name_splits(name):
    """The list shows one string; the API wants first and last name separately."""
    words = name.split(" ")
    return [(" ".join(words[:n]), " ".join(words[n:])) for n in range(1, len(words))] or [(name, "")]


def fetch(name, year, wanted):
    """Full records for the wanted ids, all filed under one name."""
    found = {}
    for y in (year, None):
        for first, last in name_splits(name):
            params = {"Firstname": first, "Lastname": last}
            if y:
                params["YearSelectedValues"] = y
            text = get("/Api/Declarations", params).text.replace("\\u0000", "")
            for d in json.loads(text):
                if d["Id"] in wanted:
                    found[d["Id"]] = d
            if len(found) == len(wanted):
                return list(found.values())
    return list(found.values())


# ---------- cleaning ----------

def text(v):
    return (v or "").strip() or None


def to_date(v):
    """DD.MM.YYYY. The source uses 01.01.1900 for 'no date'."""
    if not text(v):
        return None
    d, m, y = v.strip().split(".")
    return None if y == "1900" else date(int(y), int(m), int(d))


def direction(v):
    return {1: "in", 2: "out"}[v]


def debt(v):
    return {1: False, 2: True}[v]


def acquired(e):
    on = to_date(e["PurchaseDate"])
    return on, e["PurchaseYear"] or (on.year if on else None)


ASSETS = {
    "property": ("Properties",
        "kind address area share_pct acquired_how acquired_on acquired_year price currency in_georgia buildings",
        lambda e: (text(e["PropertyType"]), text(e["Address"]), e["Area"], e["Share"], text(e["PurchaseForm"]),
                   *acquired(e), e["Price"], text(e["CurrencyName"]),
                   None if not text(e["IsRegisteredInGeorgia"])
                   else e["IsRegisteredInGeorgia"].strip() == "რეგისტრირებულია საქართველოში",
                   text(e["BlockList"]))),
    "movable": ("MovableProperties",
        "kind details share_pct acquired_how acquired_on acquired_year price currency",
        lambda e: (text(e["PropertyType"]), text(e["Details"]), e["Share"], text(e["PurchaseForm"]),
                   *acquired(e), e["Price"], text(e["CurrencyName"]))),
    "bank_account": ("BankAccounts",
        "bank kind is_debt amount currency",
        lambda e: (text(e["BankName"]), text(e["AccountType"]), debt(e["Type"]), e["Amount"], text(e["Currency"]))),
    "cash": ("Cashes",
        "amount currency source",
        lambda e: (e["Amount"], text(e["Currency"]), text(e["Source"]))),
    "job": ("Jobs",
        "employer position income currency started_on ended_on",
        lambda e: (text(e["Organisation"]), text(e["Position"]), e["Amount"], text(e["Currency"]),
                   to_date(e["StartDate"]), to_date(e["EndDate"]))),
    "contract": ("Contracts",
        "kind subject agency value currency direction result result_currency signed_on effective_on ends_on ends_note",
        lambda e: (text(e["ContractType"]), text(e["Subject"]), text(e["Agency"]), e["Amount"], text(e["Currency"]),
                   direction(e["Type"]), e["Income"], text(e["IncomeCurrency"]), to_date(e["StartDate"]),
                   to_date(e["EffectiveDate"]), to_date(e["EndDate"]), text(e["EndDateName"]))),
    "gift": ("Gifts",
        "kind value currency given_by",
        lambda e: (text(e["Type"]), e["Amount"], text(e["Currency"]), text(e["Relationship"]))),
    "other_flow": ("InOuts",
        "kind direction amount currency",
        lambda e: (text(e["InOutKind"]), direction(e["Type"]), e["Amount"], text(e["Currency"]))),
    "business": ("Enterprice",
        "name legal_form role address registered_with registered_on started_on ended_on ends_note "
        "share_pct income income_currency",
        lambda e: (text(e["Name"]), text(e["OtherAbbreviationName"]) or text(e["AbbreviationName"]),
                   text(e["PartnershipFormName"]), text(e["EnterpriseAddress"]), text(e["RegistrationAgency"]),
                   to_date(e["RegisterDate"]), to_date(e["StartDate"]), to_date(e["EndDate"]), text(e["EndDateName"]),
                   e["Share"], e["Income"], text(e["IncomeCurrencyName"]))),
    "security": ("Securities",
        "kind issuer quantity nominal currency paid paid_currency acquired_how acquired_year",
        lambda e: (text(e["SecuritiesType"]), text(e["Emitent"]), e["Quantity"], e["Nominal"], text(e["Currency"]),
                   e["Amount"], text(e["AmountCurrency"]), text(e["PurchaseFormName"]), text(e["PurchaseYear"]))),
}


def owner(d, members, e):
    """(owner, owner_no). OwnerId is empty for the declarant, which settles the rare
    case of a relative with the declarant's exact name."""
    name = (squash(e["OwnerFirstName"]), squash(e["OwnerLatsName"]))
    no = members.get(name)
    if name == (squash(d["FirstName"]), squash(d["LastName"])) and not (no and e["OwnerId"]):
        return "declarant", None
    return ("relative", no) if no else ("unknown", None)


def rows_for(d):
    """Every table row for one declaration. Co-owners and partners stay with their parent."""
    did, out, members = d["Id"], defaultdict(list), {}
    for no, m in enumerate(d["FamilyMembers"], 1):
        first, last = squash(m["FirstName"]), squash(m["LastName"])
        members.setdefault((first, last), no)
        out["family_member"].append((did, no, first, last, text(m["Relationship"]), to_date(m["BirthDate"]),
                                     text(m["BirthPlace"]), text(m["Comment"])))
    for table, (key, _, convert) in ASSETS.items():
        for e in d[key]:
            children = []
            if table == "property":
                children = [(text(s["FirstName"]), text(s["LastName"]), s["Share"]) for s in e["Shareholders"]]
            elif table == "business":
                children = [(text(p["FullName"]) or text(p["Name"]),) for p in e["EnterprisePartners"]]
            out[table].append(((did, *owner(d, members, e), *convert(e), text(e["Comment"])), children))
    for e in d["LinkedEnterprice"]:
        out["linked_business"].append((
            did, text(e["Name"]), text(e["OtherAbbreviationName"]) or text(e["AbbreviationName"]),
            text(e["EnterpriceName"]), text(e["LinkedOtherAbbreviationName"]) or text(e["LinkedAbbreviationName"]),
            text(e["ActivityType"]), e["Share"]))
    return out


# ---------- database ----------

def connect():
    env = Path(__file__).resolve().parent.parent / ".env"
    if "DATABASE_URL" not in os.environ and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("DATABASE_URL="):
                os.environ["DATABASE_URL"] = line.split("=", 1)[1].strip().strip("\"'")
    # Neon's pooled address doesn't support the session lock taken below.
    url = os.environ["DATABASE_URL"].replace("-pooler.", ".", 1)
    for attempt in range(3):
        try:
            return psycopg.connect(url, autocommit=True, connect_timeout=30, keepalives_idle=30)
        except psycopg.OperationalError:
            if attempt == 2:
                if ON_GITHUB:  # the full message names the server and the user, and these logs are public
                    sys.exit("Could not connect to the database.")
                raise
            time.sleep(10)


def copy(cur, table, columns, rows):
    if rows:
        with cur.copy(f"copy app.{table} ({', '.join(columns)}) from stdin") as c:
            for r in rows:
                c.write_row(r)


def person_ids(cur, keys):
    keys = list(keys)
    ids = {(f, l, b): i for f, l, b, i in cur.execute(
        "select i.* from app.person_identity i join unnest(%s::text[], %s::text[], %s::date[]) "
        "as k (f, l, b) on (i.first_name, i.last_name, i.birth_date) = (k.f, k.l, k.b)",
        [list(c) for c in zip(*keys)])}
    new = [k for k in keys if k not in ids]
    if new:
        fresh = [i for i, in cur.execute(
            "select nextval(pg_get_serial_sequence('app.person', 'id')) from generate_series(1, %s)", (len(new),))]
        copy(cur, "person", ["id", "first_name", "last_name"], [(i, *k[:2]) for i, k in zip(fresh, new)])
        copy(cur, "person_identity", ["first_name", "last_name", "birth_date", "person_id"],
             [(*k, i) for i, k in zip(fresh, new)])
        ids.update(zip(new, fresh))
    return ids


def store(conn, records):
    """Saves records in one transaction. Returns (new, changed)."""
    hashed = {d["Id"]: (hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest(), d)
              for d in records}
    with conn.transaction(), conn.cursor() as cur:
        latest = dict(cur.execute(
            "select distinct on (declaration_id) declaration_id, content_hash from raw.declaration_version "
            "where declaration_id = any(%s) order by declaration_id, last_seen_at desc", (list(hashed),)).fetchall())
        cur.executemany(
            "insert into raw.declaration_version (declaration_id, content_hash, body) values (%s, %s, %s) "
            "on conflict (declaration_id, content_hash) do update set last_seen_at = now()",
            [(i, h, Jsonb(d)) for i, (h, d) in hashed.items()])
        todo = [d for i, (h, d) in hashed.items() if latest.get(i) != h]
        write_app(cur, todo)
    changed = sum(d["Id"] in latest for d in todo)
    return len(todo) - changed, changed


def write_app(cur, records):
    if not records:
        return
    cur.execute("delete from app.declaration where id = any(%s)", ([d["Id"] for d in records],))
    key = lambda d: (squash(d["FirstName"]), squash(d["LastName"]), to_date(d["BirthDate"]))
    people = person_ids(cur, {key(d) for d in records})
    orgs = sorted({squash(d["Organisation"]) for d in records})
    cur.execute("insert into app.organisation (name) select unnest(%s::text[]) on conflict do nothing", (orgs,))
    org_ids = dict(cur.execute("select name, id from app.organisation where name = any(%s)", (orgs,)).fetchall())
    copy(cur, "declaration",
         "id person_id organisation_id position submitted_on edited_on birth_place".split(),
         [(d["Id"], people[key(d)], org_ids[squash(d["Organisation"])], squash(d["Position"]),
           to_date(d["DeclarationSubmitDate"]), to_date(d["DateEdited"]), text(d["BirthPlace"])) for d in records])

    rows = defaultdict(list)
    for d in records:
        for table, r in rows_for(d).items():
            rows[table] += r
    copy(cur, "family_member",
         "declaration_id member_no first_name last_name relationship birth_date birth_place comment".split(),
         rows["family_member"])
    for table, (_, columns, _) in ASSETS.items():
        if not rows[table]:
            continue
        ids = [i for i, in cur.execute(
            "select nextval(pg_get_serial_sequence(%s, 'id')) from generate_series(1, %s)",
            (f"app.{table}", len(rows[table])))]
        copy(cur, table, ["id", "declaration_id", "owner", "owner_no", *columns.split(), "comment"],
             [(i, *row) for i, (row, _) in zip(ids, rows[table])])
        children = [(i, *c) for i, (_, cs) in zip(ids, rows[table]) for c in cs]
        if table == "property":
            copy(cur, "property_co_owner", "property_id first_name last_name share_pct".split(), children)
        elif table == "business":
            copy(cur, "business_partner", "business_id name".split(), children)
    copy(cur, "linked_business",
         "declaration_id name legal_form linked_name linked_legal_form activity share_pct".split(),
         rows["linked_business"])


class Run:
    """Counts progress, and keeps one bad declaration from stopping the rest."""

    def __init__(self, conn):
        self.conn, self.pending, self.failures = conn, [], []
        self.fetched = self.new = self.changed = 0
        self.site_total = None

    def __enter__(self):
        if not self.conn.execute("select pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
            sys.exit("Another sync is already running.")
        self.conn.execute("update raw.sync_run set status = 'failed', finished_at = now(), error = 'interrupted' "
                          "where status = 'running'")
        self.id = self.conn.execute("insert into raw.sync_run default values returning id").fetchone()[0]
        return self

    def add(self, records):
        self.pending += records
        if len(self.pending) >= BATCH:
            self.flush()

    def flush(self):
        batch, self.pending = self.pending, []
        if not batch:
            return
        try:
            self.count(store(self.conn, batch), len(batch))
        except (psycopg.OperationalError, psycopg.InterfaceError):
            raise
        except Exception:
            for d in batch:
                try:
                    self.count(store(self.conn, [d]), 1)
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    raise
                except Exception as e:
                    self.fail(d["Id"], e)

    def count(self, result, n):
        self.fetched += n
        self.new += result[0]
        self.changed += result[1]

    def fail(self, what, why):
        self.failures.append(f"{what}: {type(why).__name__ if isinstance(why, Exception) else ''} {why}"[:300])

    def __exit__(self, kind, error, _):
        if not error:
            self.flush()
        problems = self.failures + ([f"{kind.__name__}: {error}"[:300]] if error else [])
        print(f"{'FAILED' if error else 'Done'}: {self.fetched} fetched, {self.new} new, "
              f"{self.changed} changed, {len(self.failures)} failed", flush=True)
        for p in problems[:20]:
            print("  " + p)
        if self.conn.closed:
            return
        self.conn.execute(
            "update raw.sync_run set finished_at = now(), status = %s, fetched = %s, new_count = %s, "
            "changed = %s, error = %s, site_total = %s where id = %s",
            ("failed" if problems else "ok", self.fetched, self.new, self.changed,
             "\n".join(problems[:50]) or None, None if error else self.site_total, self.id))


def fetch_all(run, wanted):
    """wanted: {(name, year): {ids}}"""
    total, done, start = sum(map(len, wanted.values())), 0, time.time()
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(fetch, name, year, ids): (name, year, ids) for (name, year), ids in wanted.items()}
        try:
            for n, job in enumerate(as_completed(jobs), 1):
                _, _, ids = jobs[job]
                try:
                    records = job.result()
                except (requests.RequestException, ValueError) as e:
                    run.fail(sorted(ids), e)
                    continue
                for missing in ids - {d["Id"] for d in records}:
                    run.fail(missing, "listed on the site but not returned by the API")
                run.add(records)
                done += len(ids)
                if n % 250 == 0:
                    print(f"  {done}/{total} after {(time.time() - start) / 60:.1f} min", flush=True)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise


def group(listed, year):
    out = defaultdict(set)
    for i, name in listed.items():
        out[name, year].add(i)
    return out


# ---------- commands ----------
# Listing takes minutes, and Neon drops connections after five idle ones, so list first and connect after.

def known_ids(conn):
    return {i for i, in conn.execute("select id from app.declaration")}


def cmd_year(year):
    listed = list_year(year)
    with connect() as conn, Run(conn) as run:
        known = known_ids(conn)
        new = {i: n for i, n in listed.items() if i not in known}
        print(f"{year}: {len(listed)} on the site, {len(new)} not loaded yet", flush=True)
        fetch_all(run, group(new, year))
    return run


def cmd_update(full=False):
    # The total can hide a new declaration if another was taken down the same day, so once a week the whole list is read.
    full = full or date.today().weekday() == 6
    # 1. Anything new? One request: the site's total, and the newest page.
    newest, _, total = list_page(1)
    with connect() as conn:
        known = known_ids(conn)
        last = conn.execute("select site_total from raw.sync_run where site_total is not null "
                            "order by id desc limit 1").fetchone()
        if not full and last and last[0] == total and all(i in known for i, _, _ in newest):
            print(f"Nothing new: still {total} declarations on the site.", flush=True)
            with Run(conn) as run:
                run.site_total = total
            return run
    # 2. Which ones?
    new = find_new(known, None if full or not last else total - last[0])
    print(f"{total} on the site, {last[0] if last else 'unknown'} last time: {len(new)} to import"
          f"{' (whole list read)' if full else ''}", flush=True)
    with connect() as conn, Run(conn) as run:
        # 3. Import only those.
        wanted = defaultdict(set)
        for i, name, submitted in new:
            wanted[name, submitted.year].add(i)
        fetch_all(run, wanted)
        run.flush()
        run.site_total = total - (len(new) - run.fetched)  # so the next update looks for any that failed
    return run


def cmd_import(path):
    with connect() as conn, Run(conn) as run:
        for d in json.loads(Path(path).read_text()):
            run.add([d])
    return run


def cmd_check(conn):
    """Row counts in each table against the newest stored JSON."""
    latest = ("(select distinct on (declaration_id) body from raw.declaration_version "
              "order by declaration_id, last_seen_at desc)")
    keys = {"family_member": "FamilyMembers", "linked_business": "LinkedEnterprice",
            **{t: k for t, (k, _, _) in ASSETS.items()}}
    sums = ", ".join(f"coalesce(sum(jsonb_array_length(body->'{k}')), 0)" for k in keys.values())
    expected = conn.execute(f"select count(*), {sums} from {latest} v").fetchone()
    expected = dict(zip(["declaration", *keys], expected))
    for table, parent, child in (("property_co_owner", "Properties", "Shareholders"),
                                 ("business_partner", "Enterprice", "EnterprisePartners")):
        expected[table] = conn.execute(
            f"select coalesce(sum(jsonb_array_length(e->'{child}')), 0) from {latest} v, "
            f"jsonb_array_elements(body->'{parent}') e").fetchone()[0]
    ok = True
    for table, want in expected.items():
        have = conn.execute(f"select count(*) from app.{table}").fetchone()[0]
        ok &= have == want
        print(f"{'ok  ' if have == want else 'DIFF'} {table:18} {have:>8} of {want}")
    owners = " union all ".join(f"select owner from app.{t}" for t in ASSETS)
    print("owners:", dict(conn.execute(f"select owner, count(*) from ({owners}) x group by 1").fetchall()))
    print("size:", conn.execute("select pg_size_pretty(pg_database_size(current_database()))").fetchone()[0])
    return ok


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("year").add_argument("year", type=int)
    sub.add_parser("update").add_argument("--full", action="store_true")
    sub.add_parser("import").add_argument("file")
    sub.add_parser("check")
    a = p.parse_args()
    if a.cmd == "year" and a.year < START.year:
        p.error(f"only {START.year} onwards is supported")
    if a.cmd == "check":
        with connect() as conn:
            sys.exit(0 if cmd_check(conn) else 1)
    run = {"year": lambda: cmd_year(a.year),
           "update": lambda: cmd_update(a.full),
           "import": lambda: cmd_import(a.file)}[a.cmd]()
    sys.exit(1 if run.failures else 0)


if __name__ == "__main__":
    main()
