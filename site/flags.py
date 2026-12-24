"""Red flags: circumstances in one declaration that are worth a closer look.

A flag is a signal, not proof of wrongdoing. Every rule uses only what the official declared, skips cases
with an ordinary explanation where the declaration gives one, and returns the evidence shown to the reader
as (label, value) pairs. Sources:
  law   Law of Georgia on the Fight against Corruption (No 982), matsne.gov.ge/en/document/view/33550
  TI    Transparency International, Designing Political Integrity Risk Indicators (interests in the field an
        official oversees, control through others, sudden enrichment, information that goes missing)
  StAR  World Bank / UNODC, Automated Risk Analysis of Asset and Interest Declarations (2021), appendix
"""
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median

CASH = 100_000          # lari held as cash
LOAN = 50_000           # lari lent or borrowed outside a bank
INCOME, TIMES = 150_000, 4  # own income from work: at least this many lari, and this many times what colleagues typically have
PEERS = 10              # colleagues needed for a comparison within one institution
GAP = 100_000           # lari of growth that declared money does not cover
CHEAP_M2 = 150          # lari per square metre for a flat in Tbilisi or Batumi
CHEAP_SINCE = 2015
MANY_VEHICLES = 5       # flagged above this
BULK = 3                # homes or business premises bought in one year
# Before this, about one published declaration in ten has an empty property section, in the official PDF too.
COMPLETE_SINCE = date(2024, 9, 1)

# code: (title, explanation). English versions are in terms.json.
FLAGS = {
    "company": ("ხელმძღვანელობს კომპანიას ან ეწევა მეწარმეობას თანამდებობაზე ყოფნისას",
                "დეკლარანტი მითითებულია კომპანიის მოქმედ დირექტორად ან მმართველი ორგანოს წევრად, ან აქვს შემოსავალი როგორც ინდივიდუალურ მეწარმეს. კანონი საჯარო მოსამსახურეს ზოგადად უკრძალავს სამეწარმეო საქმიანობას და საწარმოში თანამდებობის დაკავებას (მუხლი 13)."),
    "job": ("ანაზღაურებადი სამუშაო კერძო კომპანიაში თანამდებობის პარალელურად",
            "დეკლარაციის მიხედვით, კერძო კომპანიაში მუშაობა თანამდებობაზე ყოფნის პერიოდს ემთხვევა. სწავლება არ ითვლება. კანონი სხვა ანაზღაურებად სამუშაოს ზოგადად ზღუდავს (მუხლი 13)."),
    "relative": ("ოჯახის წევრი იმავე უწყებაში მუშაობს",
                 "კანონი კრძალავს ახლო ნათესავის უკონკურსოდ დანიშვნას თანამდებობის პირის დაქვემდებარებაში (მუხლი 13). დეკლარაციიდან არ ჩანს, ვინ ვის ექვემდებარება."),
    "partner": ("საერთო კომპანია იმავე უწყების სხვა თანამდებობის პირთან",
                "ორივე ერთსა და იმავე კომპანიას ასახელებს და ერთმანეთის ოჯახის წევრად არ არის მითითებული."),
    "field": ("ბიზნესი იმ სფეროში, რომელსაც მისი უწყება განაგებს",
              "დეკლარანტს ან ოჯახის წევრს აქვს კომპანია, რომლის სახელი იმავე სფეროზე მიუთითებს, რომელშიც დეკლარანტი მუშაობს, მაგალითად, სამშენებლო კომპანია და ინფრასტრუქტურის სამსახური. სფეროს კომპანიის სახელით ვადგენთ, ამიტომ დამთხვევა შეიძლება შემთხვევითი იყოს."),
    "handed": ("კომპანია ოჯახის წევრზე გადავიდა",
               "წინა წლის დეკლარაციაში კომპანია თავად დეკლარანტის იყო, ახლა კი მხოლოდ ოჯახის წევრს აქვს მითითებული. კანონი ზოგ შემთხვევაში წილის სხვისთვის გადაცემას ითხოვს, მაგრამ ოჯახში გადასვლა ინტერესთა კონფლიქტს არ ხსნის."),
    "income": ("უჩვეულოდ მაღალი შემოსავალი",
               "დეკლარანტის შრომითი შემოსავალი სულ მცირე ოთხჯერ აღემატება მისი კოლეგების ტიპურ შემოსავალს იმავე წელს და 150,000 ლარი ან მეტია. ტიპურია უწყების შუა მაჩვენებელი: ნახევარს ამაზე მეტი აქვს, ნახევარს ნაკლები. თუ უწყებაში 10-ზე ნაკლები დეკლარანტია, ვადარებთ იმავე ტიპის უწყებებს, საზღვარგარეთ მომუშავე დიპლომატებს კი ერთმანეთს. ეს ზღვრები ჩვენი შერჩეულია და არა კანონით დადგენილი. მიზეზი შეიძლება მაღალი ხელფასი ან შეცდომაც იყოს."),
    "gap": ("დანაზოგი და შენაძენი დეკლარირებულ შემოსავალს აღემატება",
            "ვადარებთ წინა წლის დეკლარაციას: დანაზოგის ზრდას ვუმატებთ წლის შენაძენებს და ვაკლებთ ოჯახის ყველა დეკლარირებულ შემოსავალს, სესხს, საჩუქარსა და გაყიდვას, მათ შორის შენიშვნებში ახსნილს. რეგულარულ შემოსავალს ორმაგად ვითვლით, რადგან თარიღები ზუსტად არ ემთხვევა. ნიშანი ჩნდება, თუ 100,000 ლარზე მეტი მაინც დაუფარავი რჩება."),
    "cash": ("დიდი ოდენობით ნაღდი ფული", "ოჯახს დეკლარირებული აქვს 100,000 ლარი ან მეტი ნაღდი ფულის სახით. ნაღდი ფულის წარმოშობის გადამოწმება რთულია."),
    "gift": ("დიდი საჩუქარი არანათესავისგან",
             "გამცემი მითითებულია მეგობრად, ნაცნობად, კოლეგად ან სხვა არანათესავად, ხოლო საჩუქრის ღირებულება აღემატება კანონის ზღვარს: დეკლარანტისთვის წლიური ხელფასის 5%-ს, ოჯახის წევრისთვის 500 ლარს (მუხლი 5)."),
    "loan": ("დიდი სესხი ბანკის გარეშე",
             "50,000 ლარი ან მეტი, გაცემული ან აღებული ზეპირი ან კერძო შეთანხმებით."),
    "price": ("ქონება შეძენილია ფასის მითითების გარეშე ან უჩვეულოდ იაფად",
              "ან ბოლო პერიოდში ნაყიდ უძრავ ქონებას ფასი არ აქვს მითითებული, ან 2015 წლიდან თბილისში ან ბათუმში ნაყიდი ბინა კვადრატულ მეტრზე 150 ლარზე ნაკლები ღირდა. სახელმწიფოსგან 1 ლარად მიღებული ბინები არ ითვლება. მიზეზი შეიძლება შეცდომაც იყოს."),
    "vanished": ("ქონება გაქრა დეკლარაციიდან გაყიდვის მითითების გარეშე",
                 "ბინა, სახლი, აგარაკი ან კომერციული ფართი წინა წლის დეკლარაციაში იყო, ახლა აღარ არის, ხოლო გაყიდვა ან ჩუქება მითითებული არ არის. ვადარებთ მხოლოდ 2024 წლის სექტემბრიდან ჩაბარებულ დეკლარაციებს."),
    "bulk": ("ერთ წელიწადში ნაყიდი სამი ან მეტი ბინა, სახლი ან კომერციული ფართი",
             "ოჯახმა ერთ წელიწადში იყიდა სამი ან მეტი ბინა, სახლი, აგარაკი ან კომერციული ფართი. სწრაფი ზრდა შეიძლება გამდიდრების ნიშანი იყოს."),
    "vehicles": ("უჩვეულოდ ბევრი სატრანსპორტო საშუალება",
                 "ოჯახს დეკლარირებული აქვს ხუთზე მეტი ავტომანქანა, სატვირთო, ავტობუსი ან მოტოციკლი. ტრაქტორები, მისაბმელები და გაყიდულად მითითებული მანქანები არ ითვლება."),
    "offshore": ("კომპანია ოფშორულ იურისდიქციაში",
                 "კომპანია რეგისტრირებულია ქვეყანაში ან ტერიტორიაზე, რომელიც ცნობილია დაბალი გადასახადებით ან მესაკუთრეთა დამალვით, მაგალითად, ბრიტანეთის ვირჯინიის კუნძულებზე."),
}

plain = lambda s: re.sub(r"[^ა-ჰa-z0-9]", "", (s or "").lower())
company = lambda s: re.sub(r"^(შპს|სს|სპს|კს|ააიპ|აიპ)", "", plain(s))
institution = lambda s: re.sub(r"^(სსიპ|ააიპ|შპს|სს)?(საქართველოს)?", "", plain(s))
gel_text = lambda v: f"{v:,.0f} ₾"

RUNS = re.compile("დირექტორ|საბჭო|გამგეობ|პროკურისტ")
# Any note that says "no longer", "cannot", "stopped", "sold", "handed over" and the like: the role is not clearly live.
IDLE = re.compile(r"(^|\W)(არ|ვერ|აღარ|არც|არასდროს|არასოდეს|არანა\w+|არავითარ\w*)(\W|$)|უმოქმედ|უფუნ|არააქტიურ|არაფუნ|პასიურ|შეჩერ|შეუჩერ|შეწყვ|შეწყდ"
                  r"|ლიკვიდ|გაუქმ|ამოწერ|ამოვეწერ|გადავდექ|გადადგ|გათავისუფლ|დათმობ|დავთმ|ვიყავი|ყოფილი|ცვლილებ"
                  r"|მინდობ|მინდვ|გადაეც|გადავეც|გადაცემ|გადმოეც|გასხვის|გავასხვ|გავყიდ|გაიყიდ|გაყიდ|სახელმწიფო|მუნიციპალ")
PRIVATE = re.compile(r"^\W*(შპს|სს|ი/?მ|ინდ)\b")
NOT_A_JOB = re.compile("მომსახურებ|მომხმარ|მოსარგებ|დაზღვე|სადაზღვევ|ყოფილი|აბონენტ")
# Money from a share, rent or a refund, given as the "position". Owning a share is not in itself other paid work.
NOT_PAID_WORK = re.compile("დამფუ|მეწილე|მოწილე|წილის|აქციონერ|დივიდენდ|იჯარ|მეიჯარ|გაქირავ|^კლიენტი|(?<!არა)მესაკუთრე|ბიზნეს ?პარტნიორ"
                           "|თანხის დაბრუნ|ხარჯი$|საკრედიტო ბარათ|მიწის სარგებლ|წიგნების რეალიზ|მსმენელი|მასპინძელი|თანამდებობას არ აქვს")
TEACHING = re.compile("ლექტორ|პროფესორ|მასწავ|პედაგოგ|ტრენერ|უნივერსიტეტ|სკოლ|აკადემ|მკვლევ|ინსტრუქტორ|სასწავლ")
NOT_RELATED = re.compile("მეგობ|ნაცნობ|კოლეგ|თანამშრომ|თანამდებობ|მეჯვარე|ნათლი|მეზობ|არ არის ნათეს|პარტნიორ|კომპანი|შპს|უცხო პირ|კლასელ|კურსელ|ახლობ")
RELATED = re.compile(r"დედ|მამ|შვილ|ძმა|ძმის|მეუღ|ბები|ბაბუ|პაპ|ბიძ|დეიდ|მამიდ|ცოლ|ქმარ|რძალ|სიძ|სიმამრ|ოჯახის წევრ|(^|\s)და($|\s|-)|მშობ|ნათესავ|ნათესაურ")
BANK = re.compile("ბანკ|ბი ?სი|ბი-სი|თბს|bank|კრედ|მიკრო|საფინანს|კრისტალ|ლიბერთ|იპოთეკ|ბაზის|ტერა|ლიზინგ|განვად", re.I)
INFORMAL = re.compile("ზეპირ|არ არის რეგისტრ|არარეგისტრ|ორ პირს|მხარეთა შორის|ფიზიკურ|კერძო|ხელწერილ|^\\W*ხელშეკრულება\\W*$|პირადი|ნოტარ|სანოტარო")
STATE_SALE = re.compile("სიმბოლ|პრივატ|სამინისტრ|სახელმწიფ|მერია|მერიის|მუნიციპ|დევნილ|მემკვიდრ|ჩუქ|გადმომეც|გადმოგვეც|განვად|ეტაპ|გადაცვლ|სამსახურებრ|19\\d\\d")
EXPLAINED = re.compile("გაყიდ|გავყიდ|რეალიზ|გასხვის|მემკვიდრ|ჩუქ|დივიდ|სესხ|კრედიტ|ნასყიდ|გრანტ|პრემი|ანაზღაურ|კომპენს|მოგებ|იჯარ|ქირა|გადმორიცხ|გზავნილ|მოსაკრ|დეპოზიტ")
PRICE_IN_NOTE = re.compile(r"\d[\d., ]*\s*(ლარ|დოლ|აშშ|ევრო|usd|gel|eur|\$|€|₾)", re.I)

PREMISES = {"ბინა", "საცხოვრებელი სახლი", "აგარაკი", "კომერციული ფართი"}
# Road vehicles, also when the kind was typed in by hand; not tractors, diggers or trailers.
VEHICLE = re.compile("ავტომანქან|ავტომობილ|ავტობუს|მოტოციკლ|მოტოსატრანსპორტო|კვადროციკლ|მა[ღრ]ალი ?გან?მავლობის|ჯიპი|პიკაპ|ფურგონ|სატვირთო|სამგზავრო"
                     "|სპრინტერ|მინივენ|^ვენი|ტრანზიტ|tranzit|თვითმცლელ|თვთმცლელ|სამარშუტო|ბაგი|სპეც.*მანქანა|სატრანსპორტო საშუალება|MITTSUBISHI", re.I)
# Diplomats posted abroad are paid in foreign currency, far above colleagues in Tbilisi.
ABROAD = re.compile("ელჩ|დესპან|კონსულ|საკონსულო|მისია|წარმომადგენ|რწმუნებ")
NOT_ROAD = re.compile("მისაბმელ|მისამბელ|ტრაქტორ|წყლის")
GONE = re.compile("გაყიდ|გავყიდ|გასხვის|ვაჩუქ|გაჩუქ|ჯართ|განადგურ|აღარ")
SOLD = re.compile("გაყიდ|გავყიდ|გასხვის|რეალიზ|ჩუქ|გადაცვ|გაცვლ")
OFFSHORE = re.compile(r"(?:ვირჯინი[ის]+ კუნძ|კაიმან|პანამა|სეიშელ|ბელიზი|კვიპროს|მარშალის კუნძ|ბერმუდ|(?<!ნიუ )(?<!ნიუ-)ჯერსი|გერნსი|ანგილია|ბაჰამ|მავრიკ|გიბრალტარ"
                      "|ლიხტენშტაინ|virgin island|cayman|panama|seychelles|belize|cyprus|marshall island|bermuda|(?<!new )jersey(?! city)|guernsey|anguilla"
                      r"|bahamas|mauritius|gibraltar|liechtenstein|nevis)\w*", re.I)
# (what the office does, words in a company's name). Only clear words: company names are short and easy to misread.
FIELDS = [(re.compile(office), re.compile(name)) for office, name in (
    ("ჯანმრთ|ჯანდაც|სამედიც|საავადმყ|კლინიკ|ამბულატორ", "კლინიკ|სამედიც|მედიცინ|მედიქალ|მედიკალ|ფარმაც|აფთიაქ|ჰოსპიტ|სტომატ|დენტალ|ჯანმრთ"),
    ("განათლ", "სკოლ|უნივერსიტ|აკადემი(?!კოს)|საბავშვო|სასწავლ|საგანმანათლ|კოლეჯ"),
    ("ინფრასტრუქტ|გზების დეპარტ|მშენებლ|არქიტექტ", "მშენ|ბილდინგ|ქონსთრაქშ|კონსტრაქშ|დეველოპ|საგზაო|არქიტექტ|ბეტონ|პროექტი$"),
    ("ენერგეტ|ელექტრო", "ენერჯი|ენერგო|ენერგია|ჰესი|ჰიდრო|სოლარ|პეტროლ"),
    ("სოფლის მეურნ|სურსათ|ღვინ", "აგრო|ფერმა|სურსათ|სასუქ|ვეტერინ|ღვინ|მარან|ხორც"),
    ("კომუნიკაციების|მაუწყებ", "(?<!ჰო)ტელე|რადიო|მედია(?!ც|ტ)|კომუნიკ"),
    ("კულტურ|სპორტ", "სპორტ|თეატრ|კინო|ფილმ|ფეხბურთ|მუსიკ"),
    ("საზღვაო|ტრანსპორტ|რკინიგზ|ავიაც", "ტრანსპორტ|ტრანზიტ|შიპინგ|შიფინგ|შიფფინგ|ლოჯისტ|კარგო|საზღვაო|^ავია|ავიაკომპ|ავიახაზ"),
    ("ტურიზმ", "ტურიზ|ტურისტ|თრეველ|ტრეველ|სასტუმრო|ჰოტელ"))]


def is_vehicle(m):
    return bool(VEHICLE.search(m.kind)) and not NOT_ROAD.search(m.kind)


class Flags:
    def __init__(self, site):
        self.site, self.ds = site, site.data["declaration"]
        self.of_year = {(d.person_id, d.submitted_on.year): d for d in self.ds}
        self.names = {p.id: f"{p.first_name} {p.last_name}" for p in site.data["person"]}
        self.public = {company(d.organisation) for d in self.ds}
        self.kin = set()
        for d in self.ds:
            for m in site.by["family_member"][d.id]:
                other = site.officials.get((m.first_name, m.last_name, m.birth_date))
                if other:
                    self.kin |= {(d.person_id, other), (other, d.person_id)}
        self.owners = defaultdict(set)
        for d in self.ds:
            for b in site.by["business"][d.id]:
                if self.active(d, b) and b.role != "ინდივიდუალური მეწარმე" and len(company(b.name)) > 2:
                    self.owners[d.submitted_on.year, d.organisation, company(b.name)].add((d.person_id, plain(b.address)))

        earned = defaultdict(list)
        for d in self.ds:
            income = self.work_income(d)
            if income:
                for group in (self.colleagues(d), site.types[d.organisation]):
                    earned[d.submitted_on.year, group].append(income)
        self.typical = {k: median(v) for k, v in earned.items() if len(v) >= PEERS}

    def work_income(self, d):
        return self.site.total(d, [(j.income, j.currency) for j in self.site.by["job"][d.id] if j.owner == "declarant"])

    def colleagues(self, d):
        """(institution, posted abroad): by position, or because most of the year's pay from the ministry was in foreign currency."""
        if "საგარეო საქმეთა" not in d.organisation:
            return d.organisation, False
        foreign = self.site.total(d, [(j.income, j.currency) for j in self.site.by["job"][d.id] if j.owner == "declarant"
                                      and j.currency != "GEL" and re.search(f"საგარეო|{ABROAD.pattern}", f"{j.employer} {j.position}")])
        return d.organisation, bool(ABROAD.search(d.position)) or foreign > self.work_income(d) / 2

    @staticmethod
    def active(d, r):
        return not r.ended_on or r.ended_on > d.submitted_on

    def find(self, d):
        """{code: [(label, value), ...]} for one declaration, in the order of FLAGS."""
        former = "ყოფილი" in d.position
        found = {}
        for code in FLAGS:
            evidence = not (former and code in ("company", "job", "relative", "partner", "field", "handed")) and list(dict.fromkeys(getattr(self, code)(d)))
            if evidence:
                found[code] = evidence
        return found

    # ----- conflicts of interest

    def company(self, d):
        if d.position.strip() == "წევრი" and "საკრებულო" in d.organisation:
            return  # the law exempts ordinary members of municipal councils
        own_jobs = [company(j.employer) for j in self.site.by["job"][d.id] if j.owner == "declarant"] + [company(d.organisation)]
        for b in self.site.by["business"][d.id]:
            name = company(b.name)
            if b.owner != "declarant" or not self.active(d, b) or IDLE.search(b.comment or "") or name in self.public:
                continue
            if RUNS.search(b.role or ""):
                if not any(name in job for job in own_jobs):  # the company is the public post itself
                    yield b.role, b.name
            elif b.role == "ინდივიდუალური მეწარმე" and b.income:
                yield b.role, gel_text(self.site.gel(d, b.income, b.income_currency) or 0)

    def job(self, d):
        jobs = [j for j in self.site.by["job"][d.id] if j.owner == "declarant" and j.income]
        here = institution(d.organisation)
        office = [j for j in jobs if here in institution(j.employer) or institution(j.employer) in here]
        for j in jobs:
            if j in office or not PRIVATE.search(j.employer) or company(j.employer) in self.public:
                continue
            if not plain(j.position) or j.position in {o.position for o in office} or NOT_A_JOB.search(f"{j.employer} {j.position}") \
                    or NOT_PAID_WORK.search(j.position):
                continue
            if TEACHING.search(f"{j.employer} {j.position}") or "სახელმწიფო" in f"{j.employer} {j.comment}":
                continue
            if any((min(j.ended_on, o.ended_on) - max(j.started_on, o.started_on)).days > 60 for o in office):
                yield j.position, j.employer

    def relative(self, d):
        members = {m.member_no: m for m in self.site.by["family_member"][d.id]}
        for m in members.values():
            other = self.site.officials.get((m.first_name, m.last_name, m.birth_date))
            od = other != d.person_id and self.of_year.get((other, d.submitted_on.year))
            if od and od.organisation == d.organisation and "ყოფილი" not in od.position:
                yield m.relationship, od.position
                members[m.member_no] = None
        for j in self.site.by["job"][d.id]:
            m = j.owner == "relative" and members.get(j.owner_no)
            if m and institution(j.employer) == institution(d.organisation) and j.ended_on >= date(d.submitted_on.year - 1, 12, 1):
                yield m.relationship, j.position or j.employer

    def partner(self, d):
        for b in self.site.by["business"][d.id]:
            if not self.active(d, b):
                continue
            named = {plain(n) for n in self.site.partners[b.id]}
            for other, address in self.owners[d.submitted_on.year, d.organisation, company(b.name)]:
                if other == d.person_id or (d.person_id, other) in self.kin:
                    continue
                if (address and address == plain(b.address)) or plain(self.names[other]) in named:
                    yield self.names[other], b.name

    def field(self, d):
        own_jobs = [company(j.employer) for j in self.site.by["job"][d.id] if j.owner == "declarant"]
        names = [name for office, name in FIELDS if office.search(f"{d.organisation} {d.position}")]
        stems = lambda text: {w[:6] for w in re.findall(r"[ა-ჰ]{4,}|\d+", text)}
        office_stems = stems(f"{d.organisation} {d.position}")
        for b in self.site.by["business"][d.id]:
            c = company(b.name)
            if (names and self.active(d, b) and b.role != "ინდივიდუალური მეწარმე" and any(n.search(c) for n in names)
                    and not IDLE.search(b.comment or "") and c not in self.public and not any(c in job for job in own_jobs)
                    and not (len(stems(b.name)) > 1 and stems(b.name) <= office_stems)):  # the institution itself, spelled differently
                yield self.owner(d, b), b.name

    def handed(self, d):
        before = self.before(d)
        if not before:
            return
        held = lambda x, who: {company(b.name) for b in self.site.by["business"][x.id] if b.owner == who and self.active(x, b)}
        moved = held(before, "declarant") - held(d, "declarant") - held(before, "relative")
        for b in self.site.by["business"][d.id]:
            if b.owner == "relative" and self.active(d, b) and len(company(b.name)) > 2 and company(b.name) in moved \
                    and not re.search(r"(^|\W)(არ|ვერ|აღარ)\W", b.comment or ""):
                yield self.owner(d, b), b.name

    def offshore(self, d):
        for b in self.site.by["business"][d.id]:
            if self.active(d, b) and OFFSHORE.search(b.address or "") and not re.match("საქართველო|თბილისი|georgia", b.address, re.I):
                yield self.owner(d, b), f"{b.name} ({OFFSHORE.search(b.address)[0]})"

    def owner(self, d, r):
        if r.owner == "declarant":
            return "დეკლარანტი"
        return next((m.relationship for m in self.site.by["family_member"][d.id] if m.member_no == r.owner_no), "უცნობი")

    def before(self, d):
        return self.of_year.get((d.person_id, d.submitted_on.year - 1))

    # ----- money and property

    def vanished(self, d):
        before, by = self.before(d), self.site.by
        now, then = by["property"][d.id], before and by["property"][before.id]
        if not before or before.submitted_on < COMPLETE_SINCE or not now or len(now) >= len(then):
            return
        if any(c.direction == "in" or SOLD.search(f"{c.kind} {c.subject} {c.comment}") or "წინარე" in (c.subject or "")
               for c in by["contract"][d.id]):
            return
        if any(SOLD.search(f"{getattr(r, 'kind', '')} {getattr(r, 'source', '')} {r.comment}")
               for t in ("property", "cash", "bank_account", "other_flow", "family_member") for r in by[t][d.id]):
            return
        words = lambda a: set(re.findall(r"[ა-ჰ]{4,}|\d+", a or "")) - {"ქალაქი", "ქუჩა", "რაიონი", "სოფელი", "კორპუსი", "საქართველო",
                                                                      "მუნიციპალიტეტი", "მიკრო", "გამზირი", "დასახლება"}

        def same(p, q):
            if p.area and q.area and abs(p.area - q.area) <= max(3, p.area / 10) or p.price and (p.price, p.currency) == (q.price, q.currency):
                return True
            a, b = words(p.address), words(q.address)
            return len(a & b) >= max(2, min(len(a), len(b)) / 2)
        family = {plain(m.first_name) for m in by["family_member"][d.id]}
        for q in then:
            holder = next((plain(m.first_name) for m in by["family_member"][before.id] if m.member_no == q.owner_no), None)
            if (q.kind in PREMISES and (q.owner == "declarant" or holder in family) and not SOLD.search(q.comment or "")
                    and not any(same(q, p) for p in now)):
                yield q.kind, ", ".join(filter(None, (part.strip() for part in (q.address or "").split(",")))) + f" ({before.submitted_on.year})"

    def bulk(self, d):
        bought = [p for p in self.site.by["property"][d.id] if p.kind in PREMISES and p.acquired_how == "ნასყიდობა"
                  and p.acquired_year == d.submitted_on.year - 1 and p.area and p.area >= 15]
        if len(bought) >= BULK:
            for kind, n in Counter(p.kind for p in bought).items():
                yield kind, str(n)

    def vehicles(self, d):
        kept = [m for m in self.site.by["movable"][d.id] if is_vehicle(m) and not GONE.search(f"{m.details} {m.comment}")]
        if len(kept) > MANY_VEHICLES:
            yield "სულ", str(len(kept))
            for kind, n in Counter(m.kind for m in kept).most_common():
                yield kind, str(n)

    def income(self, d):
        income, year, group = self.work_income(d), d.submitted_on.year, self.colleagues(d)
        label = "ტიპური შემოსავალი საზღვარგარეთ მომუშავე დიპლომატებში" if group[1] else "ტიპური შემოსავალი უწყებაში"
        typical = self.typical.get((year, group))
        if not typical:
            label, typical = "ტიპური შემოსავალი იმავე ტიპის უწყებებში", self.typical.get((year, self.site.types[d.organisation]))
        if typical and income >= INCOME and income >= TIMES * typical:
            jobs = [j for j in self.site.by["job"][d.id] if j.owner == "declarant" and j.income]
            yield "შრომითი შემოსავალი", gel_text(income)
            yield label, gel_text(typical)
            yield "ყველაზე დიდი წყარო", max(jobs, key=lambda j: self.site.gel(d, j.income, j.currency) or 0).employer or "არ არის მითითებული"

    def gap(self, d):
        before = self.before(d)
        if not before:
            return
        if len(self.site.by["property"][d.id]) < len(self.site.by["property"][before.id]):
            return  # something may have been sold
        if not self.site.by["property"][before.id] and before.submitted_on < COMPLETE_SINCE:
            return  # last year's list may be incomplete, so a purchase could already have been paid for by then
        by, gel = self.site.by, lambda x, a, c: self.site.gel(x, a, c) or 0
        people = lambda x: {m.member_no: plain(m.first_name) for m in by["family_member"][x.id]}
        now_people, old_people = people(d), people(before)
        both = set(now_people.values()) & set(old_people.values()) | {None}
        who = lambda r, names: None if r.owner == "declarant" else names.get(r.owner_no, "?")

        def savings(x, names):
            return (sum(gel(x, a.amount, a.currency) for a in by["bank_account"][x.id] if not a.is_debt and not re.search("სესხ|კრედიტ|ოვერდრ", a.kind or "") and who(a, names) in both)
                    + sum(gel(x, c.amount, c.currency) for c in by["cash"][x.id] if who(c, names) in both))
        rise = savings(d, now_people) - savings(before, old_people)
        year = before.submitted_on.year
        item = lambda p: (p.kind, p.acquired_year, p.price, p.currency)  # already listed then means already paid for then
        listed = {item(p) for t in ("property", "movable") for p in by[t][before.id]}
        deals = [c for c in by["contract"][d.id] if c.direction == "out" and c.value]

        def paid(p):
            """The price, or less when a contract shows only part was paid, or the price has a zero too many."""
            full = gel(d, p.price, p.currency)
            if full > 500_000 and hasattr(p, "details"):
                return 0  # a car or other movable at that price is almost always a typing mistake
            part = [gel(d, c.result, c.result_currency) for c in deals if c.value == p.price and c.currency == p.currency and c.result]
            typo = [gel(d, c.value, c.currency) for c in deals if c.value * 10 == p.price and c.currency == p.currency]
            return min([full, *part, *typo])
        bought = sum(paid(p) for t in ("property", "movable") for p in by[t][d.id]
                     if p.acquired_how == "ნასყიდობა" and p.acquired_year == year and who(p, now_people) in both and item(p) not in listed
                     and not EXPLAINED.search(p.comment or "") and not re.search(r"19\d\d|20\d\d|განვად|ლიზინგ", p.comment or ""))
        debt = lambda x: sum(gel(x, a.amount, a.currency) for a in by["bank_account"][x.id] if a.is_debt)
        regular = (sum(gel(d, j.income, j.currency) for j in by["job"][d.id])
                   + sum(gel(d, b.income, b.income_currency) for b in by["business"][d.id]))
        oneoff = (sum(gel(d, f.amount, f.currency) for f in by["other_flow"][d.id] if f.direction == "in")
                  + sum(gel(d, g.value, g.currency) for g in by["gift"][d.id])
                  + sum(max(gel(d, c.value, c.currency), gel(d, c.result, c.result_currency)) for c in by["contract"][d.id]
                        if c.direction == "in" or (re.search("სესხ|ლიზინგ|იპოთეკ|კრედიტ", c.kind) and c.signed_on
                                                   and c.signed_on >= before.submitted_on - timedelta(days=365))))
        oneoff += max(0, debt(d) - debt(before))
        # Savings whose own note names a source, such as "sold a flat", count as declared money.
        oneoff += sum(gel(d, m.amount, m.currency) for t in ("cash", "bank_account") for m in by[t][d.id]
                      if EXPLAINED.search(f"{getattr(m, 'source', '')} {m.comment or ''}") and not getattr(m, "is_debt", False))
        if rise + bought - 2 * regular - oneoff >= GAP:
            yield "დანაზოგის ცვლილება", f"{rise:+,.0f} ₾"
            yield "წლის შენაძენები", gel_text(bought)
            yield "დეკლარირებული შემოსავალი და სხვა თანხები", gel_text(regular + oneoff)

    def cash(self, d):
        total = self.site.total(d, [(c.amount, c.currency) for c in self.site.by["cash"][d.id]])
        if total >= CASH:
            yield "ნაღდი ფული", gel_text(total)
            for c in self.site.by["cash"][d.id]:
                if c.source and re.search("[ა-ჰa-z]", c.source, re.I):
                    yield "წყარო", c.source.strip()

    def gift(self, d):
        salary = sum(self.site.gel(d, j.income, j.currency) or 0 for j in self.site.by["job"][d.id] if j.owner == "declarant")
        for g in self.site.by["gift"][d.id]:
            value, giver = self.site.gel(d, g.value, g.currency) or 0, g.given_by or ""
            limit = 0.05 * salary if g.owner == "declarant" and salary else 500
            if value > limit and NOT_RELATED.search(giver) and not RELATED.search(f"{giver} {g.comment or ''}"):
                yield giver, gel_text(value)

    def loan(self, d):
        for c in self.site.by["contract"][d.id]:
            value = self.site.gel(d, c.value, c.currency) or 0
            text = " ".join(filter(None, (c.kind, c.subject, c.agency, c.comment)))
            if "სესხ" in c.kind and value >= LOAN and INFORMAL.search(c.agency or "") and not BANK.search(text):
                yield (c.agency or "").strip(), gel_text(value)

    def price(self, d):
        for p in self.site.by["property"][d.id]:
            if p.acquired_how != "ნასყიდობა" or not p.acquired_year:
                continue
            note = p.comment or ""
            if not p.price:
                if p.acquired_year >= d.submitted_on.year - 1 and not PRICE_IN_NOTE.search(note) and not STATE_SALE.search(note):
                    yield p.kind, "ფასი არ არის მითითებული"
            elif p.kind == "ბინა" and p.area and 15 <= p.area <= 400 and p.price > 1 and re.search("თბილისი|ბათუმი", p.address or "") and p.acquired_year >= CHEAP_SINCE and not STATE_SALE.search(note):
                area = float(p.area) * float(p.share_pct or 100) / 100
                paid = self.site.gel(d, p.price, p.currency)
                if paid and area and paid / area < CHEAP_M2:
                    yield p.kind, f"{gel_text(paid)} · {float(p.area):g} მ² · {p.acquired_year}"


# ---------- political donations ----------

YEAR_LIMIT = 60_000   # lari one citizen may donate in a year: Organic Law on Political Associations of Citizens, Article 27
IN_KIND = 10_000      # lari of goods or services in one donation

DONATION_FLAGS = {
    "relatives": ("შესაძლო ნათესავების ერთობლივი შემოწირულება",
                  "ერთი და იმავე გვარის მქონე ადამიანებმა ერთსა და იმავე დღეს ერთსა და იმავე პარტიას ჯამში 60,000 ლარზე მეტი შესწირეს. ეს ერთი ადამიანის წლიურ ზღვარს აღემატება და შეიძლება მისი გვერდის ავლის გზა იყოს. თუმცა გვარის დამთხვევა ნათესაობას არ ამტკიცებს, ნათესავებსაც კი აქვთ უფლება, თითოეულმა საკუთარი თანხა შესწიროს. საწევრო შენატანები არ ითვლება."),
    "maximum": ("წლიური მაქსიმუმი ორ ან მეტ წელს",
                "შემომწირველმა 2023 წლიდან სულ მცირე ორ წელს შესწირა კანონით დაშვებული მაქსიმუმი, 60,000 ლარი. ეს ნებადართულია, მაგრამ მსხვილ და რეგულარულ შემომწირველს პარტიაზე მეტი გავლენა შეიძლება ჰქონდეს. საწევრო შენატანები არ ითვლება."),
    "inkind": ("დიდი არაფულადი შემოწირულება",
               "პარტიამ ფულის ნაცვლად მიიღო ნივთი ან მომსახურება, რომლის ღირებულება 10,000 ლარი ან მეტია. ჩანაწერში არ წერია, რა შეიწირა, ამიტომ ფასის გადამოწმება რთულია. ეს ზღვარი ჩვენი შერჩეულია და არა კანონით დადგენილი."),
}


def donation_flags(donations):
    """For each donation, in the same order: [[code, evidence, number of evidence lines]]. A flag is set on the donations it is based on."""
    fee = lambda d: "საწევრო" in d.kind
    organisation = lambda d: "იურიდიული პირის" in d.kind
    group = lambda d: (d.party_id, d.donated_on, d.donor.split()[-1])
    given, together = defaultdict(float), defaultdict(lambda: defaultdict(set))
    for d in donations:
        if not fee(d) and not organisation(d):
            given[d.donor_id, d.donated_on.year] += float(d.amount)
            # The portal repeats some records, so the same amount from one person on one day counts once here.
            together[group(d)][d.donor_id, d.donor].add(float(d.amount))
    full = defaultdict(dict)  # donor: {year: lari}
    for (donor, year), amount in sorted(given.items()):
        if amount >= YEAR_LIMIT:
            full[donor][str(year)] = amount
    out = []
    for d in donations:
        found = []
        if not fee(d) and not organisation(d):
            people = sorted(((name, sum(amounts)) for (_, name), amounts in together[group(d)].items()), key=lambda p: (-p[1], p[0]))
            total = sum(amount for _, amount in people)
            if len(people) > 1 and total > YEAR_LIMIT:
                found.append(("relatives", [("ჯამში", total), *people]))
            if len(full[d.donor_id]) > 1 and str(d.donated_on.year) in full[d.donor_id]:
                found.append(("maximum", list(full[d.donor_id].items())))
        if "არაფულადი" in d.kind and d.amount >= IN_KIND:
            found.append(("inkind", [("ღირებულება", float(d.amount))]))
        out.append([[code, [(label, gel_text(amount)) for label, amount in lines[:5]], len(lines)] for code, lines in found])
    return out
