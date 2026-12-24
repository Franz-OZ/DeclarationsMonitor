"""Builds the Declarations Monitor website as plain files in site/dist.

  python site/build.py            read what changed in Neon since the last copy, then build
  python site/build.py --fresh    read all of Neon (about 150 MB; the free plan allows 5 GB a month), then build
  python site/build.py --cached   build again from the last copy read (for design work)
"""
import csv
import hashlib
import json
import pickle
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from html import escape
from pathlib import Path

import requests

SITE_URL = "https://franz-oz.github.io/DeclarationsMonitor/"  # where the site is published
CONTACT = "DeclarationsMonitor@protonmail.com"
HERE = Path(__file__).resolve().parent
DIST, CACHE = HERE / "dist", HERE / ".cache"
sys.path.insert(0, str(HERE.parent / "sync"))
from sync import connect  # noqa: E402
from flags import DONATION_FLAGS, FLAGS, Flags, donation_flags, is_vehicle  # noqa: E402

TERMS = json.loads((HERE / "terms.json").read_text())
# Added to the address of every script and style, so a browser never pairs a new page with an old saved copy.
VERSION = hashlib.sha256(b"".join(f.read_bytes() for f in [*sorted((HERE / "static").iterdir()), HERE / "terms.json"] if f.is_file())).hexdigest()[:10]

TABLES = {
    "family_member": "declaration_id, member_no, first_name, last_name, relationship, birth_date, comment",
    "property": "declaration_id, id, owner, owner_no, kind, address, area, share_pct, acquired_how, acquired_year, price, currency, comment",
    "movable": "declaration_id, owner, owner_no, kind, details, share_pct, acquired_how, acquired_year, price, currency, comment",
    "bank_account": "declaration_id, owner, owner_no, bank, kind, is_debt, amount, currency, comment",
    "cash": "declaration_id, owner, owner_no, amount, currency, source, comment",
    "job": "declaration_id, owner, owner_no, employer, position, income, currency, started_on, ended_on, comment",
    "business": "declaration_id, id, owner, owner_no, name, legal_form, role, share_pct, income, income_currency, started_on, ended_on, address, comment",
    "security": "declaration_id, owner, owner_no, kind, issuer, quantity, paid, paid_currency, acquired_how, acquired_year, comment",
    "contract": "declaration_id, owner, owner_no, kind, subject, agency, value, currency, direction, result, result_currency, signed_on, comment",
    "gift": "declaration_id, owner, owner_no, kind, value, currency, given_by, comment",
    "other_flow": "declaration_id, owner, owner_no, kind, direction, amount, currency, comment",
    "linked_business": "declaration_id, name, legal_form, linked_name, linked_legal_form, activity, share_pct",
}


# ---------- reading ----------

class Row:
    __slots__ = ("__dict__",)

    def __init__(self, names, values):
        self.__dict__.update(zip(names, values))


def read_database(old=None):
    """{table: (column names, rows)}. With an earlier copy, only the declarations stored since then are read."""
    data, old = {}, old if old and "mark" in old else None
    with connect() as conn:
        def rows(sql, *values):
            cur = conn.execute(sql, values or None)
            return [c.name for c in cur.description], cur.fetchall()
        with conn.transaction():
            conn.execute("set transaction isolation level repeatable read, read only")
            data["mark"] = rows("select now() at")
            data["person"] = rows("select id, first_name, last_name from app.person")
            data["identity"] = rows("select first_name, last_name, birth_date, person_id from app.person_identity")
            data["declaration"] = rows("select d.id, d.person_id, o.name organisation, d.position, d.submitted_on "
                                       "from app.declaration d join app.organisation o on o.id = d.organisation_id")
            # A donor's personal number stays in the database: it is never read here, so it cannot reach the site.
            data["donation"] = rows("select d.donor_id, r.name donor, d.donor_name spelled, d.party_id, p.name party, d.donated_on, d.amount, d.kind "
                                    "from app.donation d join app.donor r on r.id = d.donor_id join app.party p on p.id = d.party_id "
                                    "order by d.donated_on desc, d.id")
            data["updated"] = rows("select (select max(finished_at) from raw.sync_run where status = 'ok' and new_count + changed > 0) at time zone 'Asia/Tbilisi' declarations, "
                                   "(select max(loaded_at) from app.donation) at time zone 'Asia/Tbilisi' donations")
            some, stale = "", set()
            if old:
                fresh = [i for i, in rows("select distinct declaration_id from raw.declaration_version where last_seen_at > %s - interval '1 hour'",
                                          old["mark"][1][0][0])[1]]
                stale = {r[0] for r in old["declaration"][1]} - {r[0] for r in data["declaration"][1]} | set(fresh)
                some = "where declaration_id = any(%s)"
            parts = {t: (f"select {columns} from app.{t} {some} order by declaration_id, {'member_no' if t == 'family_member' else 'id'}", 0) for t, columns in TABLES.items()}
            named = {"co_owner": "true", "partner": "name is not null"}
            # These two belong to a property or a business, not directly to a declaration.
            for t, child, parent, columns in (("co_owner", "property_co_owner", "property", "property_id, first_name, last_name, share_pct"),
                                              ("partner", "business_partner", "business", "business_id, name")):
                inside = f"and {parent}_id in (select id from app.{parent} {some})" if old else ""
                parts[t] = f"select {columns} from app.{child} where {named[t]} {inside} order by {parent}_id, ctid", parent
            for t, (sql, parent) in parts.items():
                names, new = data[t] = rows(sql, *([fresh] if old else []))
                if old:
                    if old[t][0] != names:
                        return read_database()  # the copy is from an earlier version of this script
                    gone = {r[1] for r in old[parent][1] if r[0] in stale} if parent else stale
                    data[t] = names, sorted([r for r in old[t][1] if r[0] not in gone] + new, key=lambda r: r[0])
            if old:
                tables = {**{t: t for t in TABLES}, "co_owner": "property_co_owner", "partner": "business_partner"}
                counts = conn.execute("select " + ", ".join(f"(select count(*) from app.{name} where {named.get(t, 'true')})" for t, name in tables.items())).fetchone()
                if wrong := [t for t, n in zip(tables, counts) if len(data[t][1]) != n]:
                    print(f"The saved copy does not match the database ({', '.join(wrong)}): reading everything.", flush=True)
                    return read_database()
                print(f"{len(fresh)} declarations read, the rest from the saved copy", flush=True)
    return data


def load(cached, fresh):
    CACHE.mkdir(exist_ok=True)
    copy = CACHE / "data.pickle"
    data = pickle.loads(copy.read_bytes()) if copy.exists() and not fresh else None
    if not (cached and data):
        data = read_database(data)
        half = copy.with_suffix(".new")
        half.write_bytes(pickle.dumps(data))
        half.replace(copy)
    return {t: [Row(names, r) for r in rows] for t, (names, rows) in data.items()}


def exchange_rates(months):
    """{(YYYY-MM, currency): lari} at the National Bank's official rate on the first of the month."""
    copy = CACHE / "rates.json"
    known = json.loads(copy.read_text()) if copy.exists() else {}
    for month in sorted(months - known.keys()):
        r = requests.get("https://nbg.gov.ge/gw/api/ct/monetarypolicy/currencies/en/json/",
                         params={"date": f"{month}-01"}, timeout=30)
        r.raise_for_status()
        known[month] = {c["code"]: c["rate"] / c["quantity"] for c in r.json()[0]["currencies"]}
        time.sleep(0.1)
    copy.write_text(json.dumps(known))
    return {(m, code): rate for m, rates in known.items() for code, rate in {**rates, "GEL": 1}.items()}


# ---------- institutions ----------

TYPES = ["პარლამენტი", "მთავრობა და სამინისტროები", "პროკურატურა", "სასამართლო", "საკრებულოები",
         "მერიები და გამგეობები", "აჭარა და აფხაზეთი (ა/რ)", "სააგენტოები და დამოუკიდებელი ორგანოები",
         "სახელმწიფო კომპანიები და ა(ა)იპ-ები", "სხვა"]
RULES = [  # the first match wins
    (8, r"^(შპს|სს|ააიპ|ა\(ა\)იპ)[\s\-–„]|^ს\.ს\."),
    (8, r"მუნიციპალიტეტის (?!საკრებულო|მერი[აი]|გამგეობა)"),
    (3, r"საერთო სასამართლოების დეპარტამენტი|იუსტიციის უმაღლესი საბჭო"),
    (7, r"^სსიპ"),
    (4, r"საკრებულო"),
    (5, r"მერია|მერიის|გამგეობა"),
    (3, r"სასამართლო"),
    (2, r"პროკურატურა"),
    (6, r"^(აჭარის|აფხაზეთის)"),
    (0, r"პარლამენტი"),
    (1, r"სამინისტრო|მთავრობ|პრეზიდენტ|სახელმწიფო მინისტრ|ადმინისტრაციულ|უსაფრთხოების საბჭო"),
    (7, r"სამსახური|კომისია|ბანკი|დამცველი|ბიურო|აპარატი|სააგენტო|საბჭო"),
]


def institution_types(names):
    """Types from institutions.csv, which people can correct; new names are added by rule."""
    path = HERE / "institutions.csv"
    known = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8-sig") as f:
            known = {r["institution"]: r["type"] for r in csv.DictReader(f)}
    for name in names:
        known.setdefault(name, TYPES[next((t for t, rule in RULES if re.search(rule, name)), 9)])
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(["institution", "type"])
        out.writerows(sorted(known.items(), key=lambda r: (TYPES.index(r[1]), r[0])))
    return {n: TYPES.index(known[n]) for n in names}


# ---------- small pieces of HTML ----------

LATIN = dict(zip("აბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰ",
                 "a b g d e v z t i k l m n o p zh r s t u p k gh q sh ch ts dz ts ch kh j h".split()))


def latin(name):
    """Georgia's official romanisation, without the apostrophes. Matches lang.js."""
    out = "".join(LATIN.get(c, c) for c in name)
    return re.sub(r"(^|[\s\-–])([a-z])", lambda m: m[1] + m[2].upper(), out)


def term(ka):
    """A label or category that lang.js can switch to English."""
    return f'<span class="t">{escape(ka)}</span>' if ka in TERMS else escape(ka or "")


def name_html(name, href=None):
    """Names are kept away from automatic translation and always shown in both scripts."""
    ka = f'<span translate="no">{escape(name)}</span>'
    if href:
        ka = f'<a href="{href}">{ka}</a>'
    la = latin(name)
    return ka if la == name else f'{ka} <span class="la" translate="no" lang="ka-Latn">{escape(la)}</span>'


def number(n):
    return f"{n:,.2f}".rstrip("0").rstrip(".")


def pct(n):
    return "" if n is None else number(n) + "%"


def day(d):
    return d.strftime("%d.%m.%Y") if d else ""


FLAG = '''<svg class="flag" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 1.5v13M3 2h9.5l-2.6 3.4 2.6 3.4H3"/></svg>'''
NOT_A_VERDICT = "დროშა ნიშნავს, რომ ღირს შემოწმება. ეს არ არის დარღვევის მტკიცებულება."
NOT_STATED = f'<small>{term("არ არის მითითებული")}</small>'


def address(v):
    """The source joins address parts with commas even when they are empty: ', , Kolagi , N 5'."""
    return escape(", ".join(filter(None, (part.strip() for part in (v or "").split(",")))))


def small(html):
    return f"<small>{html}</small>" if html else ""


def table(columns, rows):
    head = "".join(f'<th{" class=n" if c == "n" else ""}>{term(h)}</th>' for h, c in columns)
    body = "".join("<tr>" + "".join(f'<td{f" class={c}" if c else ""}>{v}</td>' for v, (_, c) in zip(r, columns)) + "</tr>"
                   for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


DECLARED = "მონაცემები ნაჩვენებია ისე, როგორც დეკლარაციებშია. წყარო: declaration.sao.ge"
PUBLISHED = "მონაცემები ნაჩვენებია ისე, როგორც სახელმწიფო აუდიტის სამსახურმა გამოაქვეყნა. წყარო: monitoring.sao.ge"
SOURCES = "მონაცემები ნაჩვენებია ისე, როგორც ოფიციალურ წყაროებშია: declaration.sao.ge და monitoring.sao.ge"


def page(title, body, root="", current="", scripts="", description="", source=DECLARED, path=""):
    def link(href, label, key):
        return f'<a href="{root}{href}"{" aria-current=page" if key == current else ""}>{term(label)}</a>'
    return f"""<!doctype html>
<html lang="ka"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><meta name="description" content="{escape(description or title)}">
<link rel="canonical" href="{SITE_URL}{path}"><meta property="og:type" content="website"><meta property="og:site_name" content="Declarations Monitor">
<meta property="og:title" content="{escape(title)}"><meta property="og:description" content="{escape(description or title)}"><meta property="og:url" content="{SITE_URL}{path}">
<link rel="stylesheet" href="{root}static/style.css?v={VERSION}"></head><body>
<header><div class="wrap"><a class="brand" translate="no" lang="en" href="{root}index.html">Declarations Monitor</a>
<nav>{link("index.html", "ქონებრივი დეკლარაციები", "officials")}{link("donations.html", "პოლიტიკური შემოწირულებები", "donations")}{link("about.html", "მონაცემების შესახებ", "about")}</nav>
<div class="langs" translate="no"><button type="button" data-lang="ka" lang="ka">ქართული</button><button type="button" data-lang="en" lang="en">English</button></div></div></header>
<main class="wrap">{body}</main>
<footer class="wrap"><p>{term(source)}</p>
<p>{term("ტექსტის თარგმნა შეგიძლიათ ბრაუზერით. უპირატესობა ენიჭება ქართულ ორიგინალს.")}</p></footer>
<script src="{root}static/terms.js?v={VERSION}"></script><script src="{root}static/lang.js?v={VERSION}"></script>{scripts}</body></html>"""


# ---------- the site ----------

class Site:
    def __init__(self, data):
        self.data = data
        self.by = {t: defaultdict(list) for t in TABLES}
        for t in TABLES:
            for r in data[t]:
                self.by[t][r.declaration_id].append(r)
        self.co_owners, self.partners, self.declarations = defaultdict(list), defaultdict(list), defaultdict(list)
        for r in data["co_owner"]:
            self.co_owners[r.property_id].append(r)
        for r in data["partner"]:
            self.partners[r.business_id].append(r.name)
        for d in sorted(data["declaration"], key=lambda d: (d.submitted_on, d.id), reverse=True):
            self.declarations[d.person_id].append(d)
        self.officials = {(i.first_name, i.last_name, i.birth_date): i.person_id for i in data["identity"]}
        self.rates = exchange_rates({d.submitted_on.strftime("%Y-%m") for d in data["declaration"]})
        self.types = institution_types({d.organisation for d in data["declaration"]})
        rules = Flags(self)
        self.flags = {d.id: rules.find(d) for d in data["declaration"]}

    def gel(self, d, amount, currency):
        """Lari at the rate for the declaration's month, or None for currencies without one."""
        rate = self.rates.get((d.submitted_on.strftime("%Y-%m"), currency))
        return float(amount) * rate if rate and amount is not None else None

    def total(self, d, pairs):
        return sum(self.gel(d, a, c) or 0 for a, c in pairs)

    def summary(self, d):
        get = lambda t: self.by[t][d.id]
        accounts = get("bank_account")
        return {
            "props": len(get("property")),
            "family_props": sum(p.owner == "relative" for p in get("property")),
            "vehicles": sum(is_vehicle(m) for m in get("movable")),
            "businesses": sum(not b.ended_on or b.ended_on > d.submitted_on for b in get("business")),
            "income": self.total(d, [(j.income, j.currency) for j in get("job") if j.owner == "declarant"]),
            "savings": self.total(d, [(a.amount, a.currency) for a in accounts if not a.is_debt]
                                  + [(c.amount, c.currency) for c in get("cash")]),
            "owed": self.total(d, [(a.amount, a.currency) for a in accounts if a.is_debt]),
        }

    # ----- one declaration

    def money(self, d, amount, currency, convert=True):
        if not amount:
            return NOT_STATED if amount is None or not currency else f"0 {escape(currency)}"
        gel = self.gel(d, amount, currency)
        html = f"{number(amount)} {escape(currency or '')}"
        if convert and gel is not None and currency != "GEL":
            html += small(f"≈ {gel:,.0f} ₾")
        return html

    def owner(self, d, members, r):
        if r.owner == "declarant":
            return term("დეკლარანტი")
        m = members.get(r.owner_no)
        return f"{term(m.relationship)}{small(name_html(m.first_name))}" if m else term("უცნობი")

    def sections(self, d):
        get = lambda t: self.by[t][d.id]
        members = {m.member_no: m for m in get("family_member")}
        own = lambda r: self.owner(d, members, r)
        note = lambda r: small(escape(r.comment or ""))
        got = lambda r: term(r.acquired_how) + small(str(r.acquired_year or ""))
        way = lambda r: term("შემოსავალი" if r.direction == "in" else "გასავალი")

        def relative(m):
            pid = self.officials.get((m.first_name, m.last_name, m.birth_date))
            href = f"{pid}.html" if pid and pid != d.person_id and pid in self.declarations else None
            return name_html(f"{m.first_name} {m.last_name}", href)

        def co_owners(p):
            people = self.co_owners[p.id]
            if not people:
                return ""
            return small(term("თანამფლობელები") + ": " + ", ".join(
                f'<span translate="no">{escape(" ".join(filter(None, (c.first_name, c.last_name))))}</span>'
                + (f" {pct(c.share_pct)}" if c.share_pct else "") for c in people))

        def business(b):
            partners = self.partners[b.id]
            return (escape(b.name) + small(term(b.legal_form)) + small(address(b.address))
                    + (small(term("პარტნიორები") + ": " + escape(", ".join(partners))) if partners else "") + note(b))

        yield "ოჯახის წევრები", [("სახელი", ""), ("კავშირი", "")], [
            (relative(m) + note(m), term(m.relationship)) for m in members.values()]
        yield "უძრავი ქონება", [("ტიპი", ""), ("მისამართი", "w"), ("ფართობი, მ²", "n"), ("წილი", "n"), ("შეძენა", ""),
                                ("ფასი", "n"), ("მფლობელი", "")], [
            (term(p.kind), address(p.address) + co_owners(p) + note(p),
             number(p.area) if p.area else "", pct(p.share_pct), got(p),
             self.money(d, p.price or None, p.currency, convert=False), own(p)) for p in get("property")]
        yield "სხვა მოძრავი ქონება და ავტომანქანები", [("ტიპი", ""), ("აღწერა", "w"), ("წილი", "n"), ("შეძენა", ""),
                                                        ("ფასი", "n"), ("მფლობელი", "")], [
            (term(m.kind), escape(m.details or "") + note(m), pct(m.share_pct), got(m),
             self.money(d, m.price or None, m.currency, convert=False), own(m)) for m in get("movable")]
        yield "ბიზნესი", [("დასახელება", "w"), ("როლი", ""), ("წილი", "n"), ("პერიოდი", "d"), ("შემოსავალი", "n"), ("მფლობელი", "")], [
            (business(b), term(b.role), pct(b.share_pct),
             day(b.started_on) + (f"–{day(b.ended_on)}" if b.ended_on else ""),
             self.money(d, b.income, b.income_currency), own(b)) for b in get("business")]
        yield "დაკავშირებული საწარმოები", [("დასახელება", ""), ("დაკავშირებული კომპანია", ""), ("საქმიანობა", "w"), ("წილი", "n")], [
            (escape(b.name) + small(term(b.legal_form)), escape(b.linked_name or "") + small(term(b.linked_legal_form)),
             escape(b.activity or ""), pct(b.share_pct)) for b in get("linked_business")]
        yield "სამსახური", [("დამსაქმებელი", "w"), ("თანამდებობა", ""), ("პერიოდი", "d"), ("შემოსავალი", "n"), ("მფლობელი", "")], [
            (escape(j.employer) + note(j), escape(j.position or ""),
             day(j.started_on) + (f"–{day(j.ended_on)}" if j.ended_on else ""),
             self.money(d, j.income, j.currency), own(j)) for j in get("job")]
        yield "საბანკო ანგარიშები", [("ბანკი", ""), ("ტიპი", ""), ("ნაშთი", "n"), ("დავალიანება", "n"), ("მფლობელი", "")], [
            (escape(a.bank) + note(a), term(a.kind), "" if a.is_debt else self.money(d, a.amount, a.currency),
             self.money(d, a.amount, a.currency) if a.is_debt else "", own(a)) for a in get("bank_account")]
        yield "ნაღდი ფული", [("თანხა", "n"), ("წყარო", "w"), ("მფლობელი", "")], [
            (self.money(d, c.amount, c.currency), term(c.source) + note(c), own(c)) for c in get("cash")]
        yield "ფასიანი ქაღალდები", [("ტიპი", ""), ("ემიტენტი", "w"), ("რაოდენობა", "n"), ("გადახდილი", "n"), ("შეძენა", ""), ("მფლობელი", "")], [
            (term(s.kind), escape(s.issuer or "") + note(s), number(s.quantity) if s.quantity else "",
             self.money(d, s.paid, s.paid_currency, convert=False), got(s), own(s)) for s in get("security")]
        yield "კონტრაქტები", [("ტიპი", ""), ("საგანი", "w"), ("მხარე", ""), ("მიმართულება", ""), ("ღირებულება", "n"), ("შედეგი", "n"), ("მფლობელი", "")], [
            (term(c.kind) + small(day(c.signed_on)), escape(c.subject or "") + note(c), escape(c.agency or ""), way(c),
             self.money(d, c.value, c.currency), self.money(d, c.result, c.result_currency), own(c)) for c in get("contract")]
        yield "საჩუქრები", [("ტიპი", "w"), ("ღირებულება", "n"), ("გამცემი", ""), ("მფლობელი", "")], [
            (term(g.kind) + note(g), self.money(d, g.value, g.currency), term(g.given_by), own(g)) for g in get("gift")]
        yield "სხვა შემოსავალი და გასავალი", [("ტიპი", "w"), ("მიმართულება", ""), ("თანხა", "n"), ("მფლობელი", "")], [
            (term(f.kind) + note(f), way(f), self.money(d, f.amount, f.currency), own(f)) for f in get("other_flow")]

    def flag_list(self, d):
        """The declaration's red flags with their evidence and the reason each one matters."""
        if not self.flags[d.id]:
            return ""
        items = "".join(
            f'<li id="f{d.id}-{code}">{FLAG}<div><b id="t{d.id}-{code}">{term(FLAGS[code][0])}</b>'
            + "".join(f"<p>{term(label)}: {term(value)}</p>" for label, value in evidence)
            + small(term(FLAGS[code][1])) + "</div></li>" for code, evidence in self.flags[d.id].items())
        return f'<section class="flags"><h3>{term("წითელი დროშები")} ({len(self.flags[d.id])})</h3><ul>{items}</ul>{small(term(NOT_A_VERDICT))}</section>'

    # ----- pages

    def person_page(self, p):
        name = f"{p.first_name} {p.last_name}"
        ds = self.declarations[p.id]
        columns = [("ჩაბარების თარიღი", "d"), ("წითელი დროშები", "marks"), ("თანამდებობა", "w"), ("უძრავი ქონება", "n"), ("ავტომანქანები", "n"),
                   ("ბიზნესი", "n"), ("შემოსავალი, ₾", "n"), ("დანაზოგი, ≈₾", "n"), ("დავალიანება, ≈₾", "n")]
        years = []
        for d in ds:
            s = self.summary(d)
            whole = lambda v: f"{v:,.0f}"
            opened = len(ds) == 1  # with several years, start closed so they can be compared
            marks = "".join(f'<button type="button" class="mark" data-flag="f{d.id}-{code}" aria-labelledby="t{d.id}-{code}">{FLAG}</button>' for code in self.flags[d.id])
            cells = (f'<button type="button" class="toggle" aria-expanded="{str(opened).lower()}" aria-controls="d{d.id}">{day(d.submitted_on)}</button>',
                     marks, escape(d.position) + small(escape(d.organisation)), str(s["props"]), str(s["vehicles"]), str(s["businesses"]),
                     whole(s["income"]), whole(s["savings"]), whole(s["owed"]))
            body = "".join(f"<h3>{term(title)} ({len(rows)})</h3>{table(names, rows)}" for title, names, rows in self.sections(d) if rows)
            years.append(
                '<tr class="year">' + "".join(f"<td class={c}>{v}</td>" for v, (_, c) in zip(cells, columns)) + "</tr>"
                f'<tr class="full"><td colspan="{len(columns)}"><div id="d{d.id}"{"" if opened else " hidden=until-found"}><div>'
                f'<p><a href="https://declaration.sao.ge/Home/DownloadPdf/{d.id}" target="_blank" rel="noopener">{term("დეკლარაციის ორიგინალი (PDF)")}</a></p>'
                f'{self.flag_list(d)}{body}</div></div></td></tr>')
        head = "".join(f'<th{" class=n" if c == "n" else ""}>{term(h)}</th>' for h, c in columns)
        latest = ds[0]
        body = (f'<h1><span translate="no">{escape(name)}</span> <span class="la" translate="no" lang="ka-Latn" style="font-size:18px;font-weight:400">{latin(name)}</span></h1>'
                f'<p class="lead">{escape(latest.position)}<br>{escape(latest.organisation)}</p>'
                f'<h2>{term("წლების მიხედვით")}</h2>'
                f'<div class="scroll years"><table><thead><tr>{head}</tr></thead><tbody>{"".join(years)}</tbody></table></div>')
        return page(f"{name} · {latin(name)} · Declarations Monitor", body, root="../", path=f"person/{p.id}.html",
                    scripts=f'<script src="../static/tip.js?v={VERSION}"></script><script src="../static/person.js?v={VERSION}"></script>', description=f"{name} ({latin(name)}): {latest.position}, {latest.organisation}")

    def years(self):
        """Years to choose from, newest first."""
        return sorted({d.submitted_on.year for d in self.data["declaration"]}, reverse=True)

    def dashboard_data(self, year=None):
        """One row per official: their declaration from that year, or their latest one with the flags of every year."""
        orgs, index, rows = [], {}, []
        for p in self.data["person"]:
            d = next((d for d in self.declarations.get(p.id, []) if year in (None, d.submitted_on.year)), None)
            if not d:
                continue
            if d.organisation not in index:
                index[d.organisation] = len(orgs)
                orgs.append([d.organisation, self.types[d.organisation]])
            s = self.summary(d)
            rows.append([p.id, f"{p.first_name} {p.last_name}", index[d.organisation], d.position, d.submitted_on.isoformat(),
                         s["props"], s["family_props"], s["vehicles"], s["businesses"], round(s["income"]),
                         [[code, evidence[:3], len(evidence)] for code, evidence in self.flags[d.id].items()] if year else self.all_flags(p.id)])
        return {"types": TYPES, "orgs": orgs, "flags": {code: title for code, (title, _) in FLAGS.items()},
                "rows": rows}

    def all_flags(self, person):
        """Each kind of flag once: the evidence from the newest declaration that has it, and all the years it was found in."""
        found = {}
        for d in self.declarations[person]:  # newest first
            for code, evidence in self.flags[d.id].items():
                found.setdefault(code, [code, evidence[:3], len(evidence), []])[3].append(d.submitted_on.year)
        return [found[code] for code in FLAGS if code in found]

    def numbers(self):
        ps = self.data["property"]
        return {"people": len(self.declarations), "declarations": len(self.data["declaration"]),
                "no_price": round(100 * sum(not p.price for p in ps) / len(ps)),
                "shared": round(100 * sum((p.share_pct or 100) < 100 for p in ps) / len(ps)),
                "newest": max(d.submitted_on for d in self.data["declaration"]),
                "donations": len(self.data["donation"]), "newest_donation": self.data["donation"][0].donated_on, "updated": self.data["updated"][0],
                "donors": len({d.donor_id for d in self.data["donation"]}), "parties": len({d.party_id for d in self.data["donation"]})}

    def donations_data(self):
        """Every donation, newest first. Donors and parties go by their database ids, so shared links keep working."""
        ds = self.data["donation"]
        kinds = KINDS + sorted({d.kind for d in ds} - set(KINDS))
        names = defaultdict(dict)  # the current spelling first, then any others, so all can be searched
        for d in ds:
            names[d.donor_id].update({d.donor: 1, d.spelled: 1})
        return {"parties": {d.party_id: d.party for d in ds}, "kinds": kinds, "donors": {i: list(n) for i, n in names.items()},
                "flags": {code: title for code, (title, _) in DONATION_FLAGS.items()},
                "rows": [[d.donated_on.isoformat(), d.donor_id, d.party_id, kinds.index(d.kind), float(d.amount), f] for d, f in zip(ds, donation_flags(ds))]}


def dashboard(years):
    options = "".join(f'<option>{y}</option>' for y in years)
    return f"""<h1>{term("საჯარო მოხელეთა ქონებრივი დეკლარაციები")}</h1>
<p class="lead">{term("მოძებნეთ და გაფილტრეთ, რა აქვთ დეკლარირებული საჯარო მოხელეებსა და მათი ოჯახის წევრებს 2023 წლიდან.")}</p>
<div class="filters">
<input id="q" type="search" data-ph="სახელი ან გვარი (ქართულად ან ლათინურად)" aria-label="ძიება / Search" autocomplete="off">
<select id="org" aria-label="უწყება / Institution"><option value="" class="t">ყველა უწყება</option></select>
<label>{term("დეკლარაციის წელი")} <select id="year"><option value="all" class="t" selected>ყველა წელი (ბოლო დეკლარაცია)</option>{options}</select></label>
<button id="clear" class="plain" type="button">{term("გასუფთავება")}</button></div>
<div class="charts">
<section class="card"><h2>{term("უწყების ტიპი")}</h2><div id="type"></div></section>
<section class="card"><h2>{term("უძრავი ქონება (ობიექტების რაოდენობა)")}</h2><div id="props"></div></section>
<section class="card"><h2>{term("საკუთარი შრომითი შემოსავალი წელიწადში, ლარი")}</h2><div id="income"></div></section>
<section class="card"><h2>{term("მოქმედი ბიზნესინტერესები")}</h2><div id="biz"></div></section>
<section class="card wide"><h2>{term("წითელი დროშები")}</h2><div id="flag"></div></section></div>
<p class="hint">{term("დააჭირეთ ზოლს გასაფილტრად. შეგიძლიათ რამდენიმეს არჩევა.")}</p>
<p class="count" aria-live="polite"><b id="count">…</b> {term("თანამდებობის პირი")}</p>
<div class="scroll"><table class="officials"><thead><tr>
<th><button type="button" data-sort="name">{term("სახელი")}</button></th>
<th><button type="button" data-sort="flags">{term("წითელი დროშები")}</button></th><th>{term("თანამდებობა")}</th>
<th><button type="button" data-sort="date">{term("დეკლარაცია")}</button></th>
<th class="n"><button type="button" data-sort="props">{term("უძრავი ქონება")}</button></th>
<th class="n"><button type="button" data-sort="cars">{term("ავტომანქანები")}</button></th>
<th class="n"><button type="button" data-sort="biz">{term("ბიზნესი")}</button></th>
<th class="n"><button type="button" data-sort="income">{term("შემოსავალი, ₾")}</button></th></tr></thead><tbody id="rows"></tbody></table>
<p id="none" hidden>{term("ვერავინ მოიძებნა. სცადეთ ნაკლები ფილტრი.")}</p></div>
<button id="more" type="button">{term("მეტის ჩვენება")}</button>
<p class="hint">{FLAG} {term(NOT_A_VERDICT)} <a href="about.html#flags">{term("როგორ ვადგენთ")}</a></p>"""


KINDS = ["ფულადი შემოწირულებები", "არაფულადი შემოწირულებები", "ფულადი საწევრო შენატანები",
         "იურიდიული პირის მიერ განხორციელებული ფულადი შემოწირულებები", "იურიდიული პირის მიერ განხორციელებული არაფულადი შემოწირულებები"]


def donations(years):
    options = "".join(f"<option>{y}</option>" for y in years)
    return f"""<h1>{term("პოლიტიკური პარტიების შემოწირულებები")}</h1>
<p class="lead">{term("მოძებნეთ და გაფილტრეთ, ვინ, როდის და რამდენი შესწირა პოლიტიკურ პარტიებს 2023 წლიდან.")}</p>
<div class="filters">
<input id="q" type="search" data-ph="შემომწირველის სახელი ან გვარი (ქართულად ან ლათინურად)" aria-label="ძიება / Search" autocomplete="off">
<label>{term("შემოწირულების წელი")} <select id="year"><option value="all" class="t" selected>ყველა წელი</option>{options}</select></label>
<button id="clear" class="plain" type="button">{term("გასუფთავება")}</button></div>
<div class="stats" aria-live="polite"><div><b id="sum">…</b><span>{term("სულ შეწირულია")}</span></div>
<div><b id="count">…</b><span>{term("შემოწირულება")}</span></div><div><b id="people">…</b><span>{term("შემომწირველი")}</span></div></div>
<div class="charts">
<section class="card wide"><h2>{term("შეწირული თანხა თვეების მიხედვით, ₾")}</h2><div class="months"><div class="scale"><span id="top"></span><span id="half"></span><span>0</span></div><div id="month"></div></div></section>
<section class="card"><h2>{term("პარტიები მიღებული თანხის მიხედვით, ₾")}</h2><div id="party" class="money"></div><button id="parties" class="plain" type="button"></button></section>
<section class="card"><h2>{term("ყველაზე მსხვილი შემომწირველები, ₾")}</h2><div id="donor" class="money"></div></section>
<section class="card"><h2>{term("ერთი შემოწირულების ოდენობა, ₾ (შემოწირულებების რაოდენობა)")}</h2><div id="size"></div></section>
<section class="card"><h2>{term("შემოწირულების ტიპი (შემოწირულებების რაოდენობა)")}</h2><div id="kind"></div><p class="hint">{term(COMPANY_BAN)} <a href="{BAN_SOURCE}" target="_blank" rel="noopener">{term("წყარო")}</a></p></section>
<section class="card wide"><h2>{term("წითელი დროშები (შემომწირველების რაოდენობა)")}</h2><div id="flag"></div></section></div>
<p class="hint">{term("დააჭირეთ ზოლს გასაფილტრად. შეგიძლიათ რამდენიმეს არჩევა.")}</p>
<h2>{term("ყველა შემოწირულება")}</h2><div id="chosen"></div>
<div class="scroll"><table class="donations"><thead><tr>
<th><button type="button" data-sort="date">{term("თარიღი")}</button></th>
<th><button type="button" data-sort="name">{term("შემომწირველის სახელი")}</button></th>
<th><button type="button" data-sort="flags">{term("წითელი დროშები")}</button></th><th>{term("პარტია")}</th><th>{term("ტიპი")}</th>
<th class="n"><button type="button" data-sort="amount">{term("თანხა, ₾")}</button></th></tr></thead><tbody id="rows"></tbody></table>
<p id="none" hidden>{term("შემოწირულება ვერ მოიძებნა. სცადეთ ნაკლები ფილტრი.")}</p></div>
<button id="more" type="button">{term("მეტის ჩვენება")}</button>
<p class="hint">{FLAG} {term(NOT_A_VERDICT)} <a href="about.html#donations-flags">{term("როგორ ვადგენთ")}</a></p>
<p class="hint">{term(SAME_NAME)} <a href="about.html#donations">{term("მონაცემების შესახებ")}</a></p>"""


COMPANY_BAN = "2023 წლის დეკემბერში მიღებული ცვლილებებით იურიდიულ პირებს პარტიებისთვის შემოწირულების გაღება აეკრძალათ, ამიტომ თითქმის ყველა შემომწირველი აქ ფიზიკური პირია."
BAN_SOURCE = "https://transparency.ge/en/post/georgias-political-finance-2023"
SAME_NAME = "ერთი და იმავე სახელის მქონე შემომწირველები შეიძლება სხვადასხვა ადამიანები იყვნენ. სახელის დამთხვევა არ ნიშნავს, რომ შემომწირველი თანამდებობის პირია."

DECREE = "https://matsne.gov.ge/ka/document/view/4526824"
LAWS = {
    "corruption": (33550, "კანონი „კორუფციის წინააღმდეგ ბრძოლის შესახებ“", "Law on the Fight against Corruption"),
    "parties": (28324, "ორგანული კანონი „მოქალაქეთა პოლიტიკური გაერთიანებების შესახებ“", "Organic Law on Political Associations of Citizens"),
}
DECLARATIONS = "https://declaration.sao.ge"
OFFICIAL_FAQ = "https://declaration.sao.ge/Home/Faq"
PORTAL = "https://monitoring.sao.ge/ka/donations"
STAR = "https://star.worldbank.org/publications/automated-risk-analysis-asset-and-interest-declarations-public-officials"
TI = "https://knowledgehub.transparencycdn.org/kproducts/How-to-Guide_Designing-Political-Integrity-Indicators_Final.pdf"


def law_url(lang, law):
    return f"https://matsne.gov.ge/{lang}/document/view/{LAWS[law][0]}"


def cite(lang, law, *articles):
    """A line under an answer: a link to the law, and the articles to look for in it."""
    word = ("Articles" if len(articles) > 1 else "Article") if lang == "en" else ("მუხლები" if len(articles) > 1 else "მუხლი")
    return (f'<small><a href="{law_url(lang, law)}" target="_blank" rel="noopener">{LAWS[law][1 + (lang == "en")]}</a>, '
            f'{word} {", ".join(articles)}</small>')


def about(n):
    """Two sections with the same four parts each. Texts are written in both languages in full; lang.js shows one."""
    link = lambda url, text: f'<a href="{url}" target="_blank" rel="noopener">{text}</a>'
    rows = lambda items: "<dl>" + "".join(f"<div><dt>{name}</dt><dd>{text}</dd></div>" for name, text in items) + "</dl>"
    folds = lambda items: "".join(f"<details><summary>{name}</summary><p>{text}</p></details>" for name, text in items)
    both = lambda ka, en: f'<div data-show="ka">{ka}</div><div data-show="en" lang="en" hidden>{en}</div>'
    source, parameters, flags, faq = "წყარო", "პარამეტრები", "წითელი დროშები", "ხშირად დასმული კითხვები"
    sections = [("declarations", "ქონებრივი დეკლარაციები", [
        ("declarations-source", source, rows([
            ("საიტი", f'საჯარო მოხელეთა ქონებრივი დეკლარაციების ოფიციალური საიტი, {link(DECLARATIONS, "declaration.sao.ge")}'),
            ("პერიოდი", "2023 წლიდან"),
            ("რაოდენობა", f'{n["declarations"]:,} დეკლარაცია, {n["people"]:,} ადამიანი'),
            ("ყველაზე ახალი", f'ჩაბარებულია {day(n["newest"])}'),
            ("განახლება", "ახალ დეკლარაციებს ყოველდღე ვამატებთ")]), rows([
            ("Website", f'The official site for public officials\' asset declarations, {link(DECLARATIONS, "declaration.sao.ge")}'),
            ("Period", "From 2023 on"),
            ("Records", f'{n["declarations"]:,} declarations by {n["people"]:,} people'),
            ("Newest", f'Submitted on {day(n["newest"])}'),
            ("Updates", "New declarations are added daily")])),
        ("declarations-parameters", parameters, rows([
            ("წელი", "დეკლარაციის ჩაბარების წელი. შემოსავალი, როგორც წესი, წინა კალენდარულ წელს ეხება. თუ არჩეულია „ყველა წელი“, მონაცემები თითოეული პირის ბოლო დეკლარაციიდანაა, წითელი დროშები კი ყველა წლის დეკლარაციიდან."),
            ("უძრავი ქონება", f'ჩანაწერების რაოდენობა და არა ღირებულება. {n["shared"]}% თანასაკუთრებაშია, ამიტომ წილი ყოველთვის ნაჩვენებია.'),
            ("ოჯახი", "რაოდენობებში შედის ოჯახის წევრების ქონებაც."),
            ("შემოსავალი", "მთავარ გვერდზე ნაჩვენებია მხოლოდ თავად დეკლარანტის შრომითი შემოსავალი არჩეული წლის დეკლარაციიდან, ხოლო თუ წელი არჩეული არ არის, ბოლო დეკლარაციიდან."),
            ("ვალუტა", "ლარში გადაყვანილია ეროვნული ბანკის ოფიციალური კურსით, დეკლარაციის ჩაბარების თვის პირველი რიცხვის მდგომარეობით. შესყიდვის ფასები არ გადაგვყავს."),
            ("სახელები", "ლათინური დაწერილობა ავტომატურია, ოფიციალური ტრანსლიტერაციის წესით, და შეიძლება განსხვავდებოდეს პირის მიერ გამოყენებულისგან.")]), rows([
            ("Year", "The year the declaration was submitted. The income in it is usually for the calendar year before. With “All years”, figures come from each person's latest declaration, and red flags from the declarations of every year."),
            ("Immovable property", f'The number of entries, not their value. {n["shared"]}% are part-owned, so the share is always shown.'),
            ("Family", "Counts include what family members hold."),
            ("Income", "The main page shows only the official's own income from work, from the declaration of the chosen year, or from the latest one if no year is chosen."),
            ("Currency", "Converted to lari at the National Bank's official rate on the first day of the month the declaration was submitted. Purchase prices are not converted."),
            ("Names", "Latin spellings are generated with the official romanisation and may differ from the spelling a person uses.")])),
        ("flags", flags,
         f"""<p>{NOT_A_VERDICT} დროშებს კომპიუტერი ადგენს მხოლოდ იმის მიხედვით, რაც დეკლარაციაში წერია. ჩანაწერი შეიძლება შეცდომით იყოს შევსებული, ხოლო გარემოებას კანონიერი ახსნა ჰქონდეს. კანონს გამონაკლისებიც აქვს. დროშის არარსებობა არ ნიშნავს, რომ დეკლარაცია შემოწმებულია.</p>
{folds(FLAGS.values())}
<p>წესები ეყრდნობა {link(law_url("ka", "corruption"), "კორუფციის წინააღმდეგ ბრძოლის შესახებ კანონს")} და {link(STAR, "მსოფლიო ბანკისა და გაეროს")} და {link(TI, "„საერთაშორისო გამჭვირვალობის“")} სახელმძღვანელოებს.</p>""",
         f"""<p>{TERMS[NOT_A_VERDICT]} Flags are set by computer, only from what the declaration says. An entry may have been filled in wrongly, and a circumstance may have a lawful explanation. The law also has exceptions. No flag does not mean a declaration has been checked.</p>
{folds((TERMS[t], TERMS[why]) for t, why in FLAGS.values())}
<p>The rules draw on Georgia's {link(law_url("en", "corruption"), "Law on the Fight against Corruption")} and on guides from the {link(STAR, "World Bank and UN")} and {link(TI, "Transparency International")}.</p>"""),
        ("declarations-faq", faq, folds([
            ("ვინ ავსებს დეკლარაციას?", f'პირები, რომელთა თანამდებობებსაც ადგენს {link(law_url("ka", "corruption"), "„კორუფციის წინააღმდეგ ბრძოლის შესახებ“ კანონის მე-2 მუხლი")} და {link(DECREE, "მთავრობის 2019 წლის 29 მარტის №178 დადგენილება")}.'),
            ("რა სიხშირით ივსება დეკლარაცია?", "თანამდებობის დაკავებიდან ორი თვის ვადაში, შემდეგ კი ყოველ წელს, იმავე თვეში. თანამდებობის დატოვების შემდეგაც: ორი თვის ვადაში, თუ იმ წელს უკვე არ არის ჩაბარებული, და კიდევ ერთხელ მომდევნო წელს. ამიტომ ჩანან აქ ყოფილი თანამდებობის პირებიც." + cite("ka", "corruption", "14")),
            ("ვინ ითვლება ოჯახის წევრად?", "მეუღლე, არასრულწლოვანი შვილი და გერი, სადაც არ უნდა ცხოვრობდნენ, და ყველა, ვინც დეკლარანტთან მუდმივად ცხოვრობს." + cite("ka", "corruption", "4")),
            ("ყველაფერი უნდა იყოს დეკლარირებული, ღირებულების მიუხედავად?", "არა. მოძრავი ქონება, მაგალითად ავტომანქანა, ივსება მაშინ, თუ მისი საბაზრო ღირებულება 10,000 ლარს აღემატება, ხელშეკრულება კი მაშინ, თუ 10,000 ლარზე მეტს ეხება. სხვა შემოსავლის ზღვარი თითოეულ შემთხვევაში 3,000 ლარია, სხვა გასავლის კი 5,000 ლარი." + cite("ka", "corruption", "15")),
            ("შემოსავალი გადასახადის ჩათვლითაა?", "არა. სამუშაოდან მიღებული შემოსავალი იწერება საშემოსავლო გადასახადის გამოკლებით და საპენსიო ფონდში გადარიცხული თანხის ჩათვლით. სამივლინებო თანხა არ ითვლება." + cite("ka", "corruption", "15")),
            ("რომელი თარიღისთვისაა ნაჩვენები საბანკო ანგარიშის ნაშთი?", "დეკლარაციის ჩაბარების თვის პირველი რიცხვისთვის." + cite("ka", "corruption", "14")),
            ("ამოწმებთ თუ არა დეკლარაციებს?", "არა. ყველა მონაცემი ისეა ნაჩვენები, როგორც დეკლარაციაში წერია."),
            ("რატომ ითვლით უძრავ ქონებას და არა მის ღირებულებას?", f'რადგან ჩანაწერების {n["no_price"]}%-ს ფასი არ აქვს მითითებული.'),
            ("ნული ნიშნავს, რომ ადამიანს ქონება არ ჰქონდა?", "ყოველთვის არა. 2024 წლის სექტემბრამდე ჩაბარებულ ზოგ დეკლარაციაში ქონების, სამსახურის ან ბიზნესის განყოფილება ცარიელია, თუმცა იმავე ადამიანს სხვა წლებში შევსებული აქვს. შემოწმებულ შემთხვევებში ქონების განყოფილება ოფიციალურ PDF-შიც ცარიელი იყო."),
            ("რატომ ჩანს ერთი და იგივე ქონება ორ ადამიანთან?", "თუ ორივე მეუღლე თანამდებობის პირია, ოჯახის ქონება ორივესთან ჩანს."),
            ("შეიძლება თუ არა გამოქვეყნებული დეკლარაციის შეცვლა?", "დეკლარანტს მისი რედაქტირება აღარ შეუძლია, სანამ ახალი დეკლარაციის შევსების დრო არ მოვა. თუ ოფიციალურ საიტზე რამე მაინც შეიცვალა, აქ შეიძლება არ აისახოს. ორიგინალის ბმული ყოველთვის მითითებულია.")])
            + f'<p>პასუხები დეკლარაციის შევსების წესებზე ეყრდნობა {link(OFFICIAL_FAQ, "ოფიციალური საიტის განმარტებებს")}.</p>', folds([
            ("Who has to submit a declaration?", f'People in the posts listed in {link(law_url("en", "corruption"), "Article 2 of the Law on the Fight against Corruption")} and in {link(DECREE, "Government Decree No 178 of 29 March 2019")} (in Georgian).'),
            ("How often is a declaration submitted?", "Within two months of taking up the post, then every year in the same month. Also after leaving: within two months, unless one was already submitted that year, and once more the following year. That is why former officials appear here too." + cite("en", "corruption", "14")),
            ("Who counts as family?", "A spouse, and children and stepchildren under 18, wherever they live, and anyone who lives with the official permanently." + cite("en", "corruption", "4")),
            ("Does everything have to be declared, whatever its value?", "No. Movable property, such as a car, is declared if its market value is above 10,000 lari, and a contract if it is for more than 10,000 lari. For other income the limit is 3,000 lari each time, and for other spending 5,000 lari." + cite("en", "corruption", "15")),
            ("Is income shown before or after tax?", "After. Income from work is declared without income tax but with the amount paid into the pension fund. Business travel allowances are not counted." + cite("en", "corruption", "15")),
            ("What date are bank balances from?", "The first day of the month the declaration was submitted." + cite("en", "corruption", "14")),
            ("Do you check the declarations?", "No. Everything is shown as written in the declaration."),
            ("Why do you count immovable properties instead of showing their value?", f'Because {n["no_price"]}% of entries have no price.'),
            ("Does zero mean the person had no property?", "Not always. In some declarations submitted before September 2024, the immovable property, work or business section is empty although the same person filled it in for other years. In the cases we checked, the property section was empty in the official PDF too."),
            ("Why does the same property appear under two people?", "If both spouses are officials, the family's property appears under each of them."),
            ("Can a published declaration be changed?", "The official can no longer edit it until a new declaration is due. If something on the official site does change, it may not appear here. The original is always linked.")])
            + f'<p>Answers on the rules for declarations are based on the {link(OFFICIAL_FAQ, "official site\'s FAQ")} (in Georgian).</p>')]),
        ("donations", "პოლიტიკური შემოწირულებები", [
        ("donations-source", source, rows([
            ("საიტი", f'სახელმწიფო აუდიტის სამსახურის პორტალი, {link(PORTAL, "monitoring.sao.ge")}'),
            ("პერიოდი", "2023 წლიდან"),
            ("რაოდენობა", f'{n["donations"]:,} შემოწირულება, {n["donors"]:,} შემომწირველი, {n["parties"]} პარტია'),
            ("ყველაზე ახალი", f'თარიღდება {day(n["newest_donation"])}'),
            ("განახლება", "ჯერჯერობით ხელით ვაახლებთ და არა ყოველდღე")]), rows([
            ("Website", f'The State Audit Office\'s portal, {link(PORTAL, "monitoring.sao.ge")}'),
            ("Period", "From 2023 on"),
            ("Records", f'{n["donations"]:,} donations by {n["donors"]:,} donors to {n["parties"]} parties'),
            ("Newest", f'Dated {day(n["newest_donation"])}'),
            ("Updates", "Updated by hand for now, not daily")])),
        ("donations-parameters", parameters, rows([
            ("წელი", "შემოწირულების თარიღის წელი."),
            ("თანხა", "ლარში, როგორც პორტალზე წერია. ჯამებში შედის არაფულადი შემოწირულებები და საწევრო შენატანებიც."),
            ("შემომწირველი", "ერთი და იმავე სახელის მქონე შემომწირველებს წყაროში მითითებული პირადი ნომრით ვასხვავებთ, ნომერს კი არ ვაქვეყნებთ."),
            ("პარტია", "სახელები ისეა, როგორც პორტალზე წერია.")]), rows([
            ("Year", "The year of the donation's date."),
            ("Amount", "In lari, as the portal gives it. Totals include non-monetary donations and membership fees."),
            ("Donor", "Donors with the same name are told apart by the personal number in the source, which we do not publish."),
            ("Party", "Names are as the portal gives them.")])),
        ("donations-flags", flags,
         f"""<p>{NOT_A_VERDICT} დროშებს კომპიუტერი ადგენს მხოლოდ შემოწირულებების ჩანაწერების მიხედვით და აჩვენებს იმ შემოწირულებებთან, რომლებსაც ეყრდნობა. ჩანაწერი შეიძლება შეცდომით იყოს შევსებული, ხოლო გარემოებას კანონიერი ახსნა ჰქონდეს. დროშის არარსებობა არ ნიშნავს, რომ შემოწირულება შემოწმებულია.</p>
{folds(DONATION_FLAGS.values())}
<p>წესები ეყრდნობა {link(law_url("ka", "parties"), "„მოქალაქეთა პოლიტიკური გაერთიანებების შესახებ“ ორგანულ კანონს")} და {link(TI, "„საერთაშორისო გამჭვირვალობის“")} სახელმძღვანელოს.</p>""",
         f"""<p>{TERMS[NOT_A_VERDICT]} Flags are set by computer, only from the donation records, and appear on the donations they are based on. A record may have been filled in wrongly, and a circumstance may have a lawful explanation. No flag does not mean a donation has been checked.</p>
{folds((TERMS[t], TERMS[why]) for t, why in DONATION_FLAGS.values())}
<p>The rules draw on Georgia's {link(law_url("en", "parties"), "Organic Law on Political Associations of Citizens")} and on a guide from {link(TI, "Transparency International")}.</p>"""),
        ("donations-faq", faq, folds([
            ("რა სიხშირით აცხადებენ პარტიები შემოწირულებებს?", "ყოველთვიურად: მიღებულ შემოწირულებებსა და საწევრო შენატანებს პარტია სახელმწიფო აუდიტის სამსახურს მომდევნო თვის არაუგვიანეს 15 რიცხვისა აცნობებს. სამსახური მათ ასევე ყოველთვიურად აქვეყნებს." + cite("ka", "parties", "26", "27¹")),
            ("რამდენის შეწირვა შეიძლება?", "ერთ მოქალაქეს წელიწადში ჯამში არაუმეტეს 60,000 ლარის შეწირვა შეუძლია, თუნდაც რამდენიმე პარტიისთვის. ზღვარი არაფულად შემოწირულებებსაც ეხება. საწევრო შენატანი წელიწადში 1,200 ლარს არ უნდა აღემატებოდეს." + cite("ka", "parties", "27")),
            ("ვის ეკრძალება შემოწირულების გაღება?", "მათ შორის საქართველოს მოქალაქეობის არმქონე პირებს, კომპანიებსა და ორგანიზაციებს, საჯარო დაწესებულებებსა და სხვა სახელმწიფოს ორგანოებს. ანონიმური შემოწირულებაც აკრძალულია." + cite("ka", "parties", "26")),
            ("როგორ უნდა გადაირიცხოს თანხა?", "მხოლოდ საბანკო გადარიცხვით, თავად შემომწირველის ანგარიშიდან, საქართველოში ლიცენზირებული ბანკიდან. სხვა პირის მეშვეობით შეწირვა აკრძალულია." + cite("ka", "parties", "27")),
            ("მხოლოდ ფული ითვლება შემოწირულებად?", "არა. შემოწირულებაა უფასოდ ან შეღავათიანი პირობით მიღებული ნივთი, მომსახურება ან სესხიც. მოხალისის უსასყიდლო შრომა არ ითვლება." + cite("ka", "parties", "25")),
            ("რა ხდება, თუ შემოწირულება წესებს არღვევს?", "პარტიამ თანხა ხუთ სამუშაო დღეში უნდა დააბრუნოს, წინააღმდეგ შემთხვევაში ის სახელმწიფო ბიუჯეტში გადაირიცხება. ანონიმური და სხვა პირის მეშვეობით შეწირული თანხა პირდაპირ ბიუჯეტში მიდის." + cite("ka", "parties", "26", "27", "27¹")),
            ("ამოწმებთ თუ არა შემოწირულებებს?", "არა. მონაცემები ისეა ნაჩვენები, როგორც სახელმწიფო აუდიტის სამსახურმა გამოაქვეყნა."),
            ("რატომ თითქმის არ ჩანს კომპანიების შემოწირულებები?", f'{COMPANY_BAN} წყარო: {link(BAN_SOURCE, "საერთაშორისო გამჭვირვალობა – საქართველო")}.{cite("ka", "parties", "26")}'),
            ("შემომწირველს თანამდებობის პირის სახელი აქვს. ეს ის ადამიანია?", SAME_NAME),
            ("რატომ მეორდება ზოგი შემოწირულება?", "ზოგი ჩანაწერი პორტალზე მეორდება: ეს შეიძლება რამდენიმე ერთნაირი გადარიცხვა იყოს ან შეცდომა, ამიტომ ყველას ვტოვებთ.")]), folds([
            ("How often do parties report donations?", "Every month: a party reports the donations and membership fees it received to the State Audit Office by the 15th of the following month. The Office also publishes them monthly." + cite("en", "parties", "26", "27¹")),
            ("How much can a person donate?", "Up to 60,000 lari a year in total, even if it goes to several parties. The limit covers non-monetary donations too. Membership fees may not exceed 1,200 lari a year." + cite("en", "parties", "27")),
            ("Who is not allowed to donate?", "Among others, people who are not citizens of Georgia, companies and organisations, public institutions and bodies of other states. Anonymous donations are banned too." + cite("en", "parties", "26")),
            ("How must a donation be paid?", "Only by bank transfer, from the donor's own account at a bank licensed in Georgia. Donating through another person is not allowed." + cite("en", "parties", "27")),
            ("Does only money count as a donation?", "No. Goods, services or loans that a party gets free or on favourable terms count too. Unpaid work by volunteers does not." + cite("en", "parties", "25")),
            ("What happens if a donation breaks the rules?", "The party must return it within five working days; otherwise it goes to the state budget. Anonymous donations and those made through another person go straight to the state budget." + cite("en", "parties", "26", "27", "27¹")),
            ("Do you check the donations?", "No. They are shown as published by the State Audit Office."),
            ("Why are there almost no donations from companies?", f'{TERMS[COMPANY_BAN]} Source: {link(BAN_SOURCE, "Transparency International Georgia")}.{cite("en", "parties", "26")}'),
            ("A donor has the same name as an official. Is it the same person?", TERMS[SAME_NAME]),
            ("Why do some donations appear more than once?", "Some records are repeated on the portal: they may be several identical payments or a mistake, so we keep them all.")]))])]
    menu = "".join(f'<a class="main" href="#{key}">{term(title)}</a>' + "".join(f'<a href="#{k}">{term(t)}</a>' for k, t, *_ in parts)
                   for key, title, parts in sections)
    body = "".join(f'<section class="topic" id="{key}"><h2>{term(title)}</h2>'
                   + f'<p class="updated">{term("ბოლო განახლება")}: <b>{day(getattr(n["updated"], key))}</b></p>'
                   + "".join(f'<details class="part" id="{k}"><summary><h3>{term(t)}</h3></summary>{both(ka, en)}</details>' for k, t, ka, en in parts) + "</section>"
                   for key, title, parts in sections)
    return page("მონაცემების შესახებ · Declarations Monitor",
                f'<h1>{term("მონაცემების შესახებ")}</h1>'
                f'<p class="lead">{term("იპოვეთ შეცდომა ან გაქვთ შეკითხვა? მოგვწერეთ:")} <a href="mailto:{CONTACT}" translate="no">{CONTACT}</a></p><div class="about"><aside>{menu}</aside><div>{body}</div></div>', current="about", path="about.html", source=SOURCES,
                scripts=f'<script src="static/about.js?v={VERSION}"></script>')


def main():
    start = time.time()
    site = Site(load("--cached" in sys.argv, "--fresh" in sys.argv))
    print(f"read in {time.time() - start:.0f}s", flush=True)
    new = HERE / ".dist-new"
    shutil.rmtree(new, ignore_errors=True)
    (new / "person").mkdir(parents=True)
    (new / "data").mkdir()
    shutil.copytree(HERE / "static", new / "static")
    (new / "static" / "terms.js").write_text("window.TERMS = " + json.dumps(TERMS, ensure_ascii=False) + ";")
    years = site.years()
    for y in years + [None]:
        (new / "data" / f"{y or 'all'}.json").write_text(json.dumps(site.dashboard_data(y), ensure_ascii=False, separators=(",", ":")))
    (new / "index.html").write_text(page("Declarations Monitor", dashboard(years), current="officials",
                                         scripts=f'<script src="static/tip.js?v={VERSION}"></script><script src="static/officials.js?v={VERSION}"></script>',
                                         description="საჯარო მოხელეთა ქონებრივი დეკლარაციები"))
    (new / "data" / "donations.json").write_text(json.dumps(site.donations_data(), ensure_ascii=False, separators=(",", ":")))
    (new / "donations.html").write_text(page("პოლიტიკური შემოწირულებები · Declarations Monitor", donations(sorted({d.donated_on.year for d in site.data["donation"]}, reverse=True)),
                                             current="donations", path="donations.html", source=PUBLISHED, description="პოლიტიკური პარტიების შემოწირულებები",
                                             scripts=f'<script src="static/tip.js?v={VERSION}"></script><script src="static/donations.js?v={VERSION}"></script>'))
    (new / "about.html").write_text(about(site.numbers()))
    updated = site.data["updated"][0]
    addresses = [("", updated.declarations), ("donations.html", updated.donations), ("about.html", max(updated.declarations, updated.donations))]
    count = 0
    for p in site.data["person"]:
        if p.id in site.declarations:
            (new / "person" / f"{p.id}.html").write_text(site.person_page(p))
            addresses.append((f"person/{p.id}.html", site.declarations[p.id][0].submitted_on))
            count += 1
    # Search engines find people's pages here: the table on the front page is drawn by a script.
    (new / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                     + "".join(f"<url><loc>{SITE_URL}{path}</loc><lastmod>{on:%Y-%m-%d}</lastmod></url>\n" for path, on in addresses) + "</urlset>\n")
    shutil.rmtree(DIST, ignore_errors=True)
    new.rename(DIST)
    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"{count} person pages, {size / 1e6:.0f} MB, {time.time() - start:.0f}s in all")
    print("institutions:", dict(Counter(TYPES[t] for t in site.types.values())))


if __name__ == "__main__":
    main()
