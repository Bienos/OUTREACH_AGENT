"""12 invented companies for tests and screenshots. Between them they show every hard case. No company, person or address here is real."""
import datetime as dt
import json

from . import company, import_people

FIRST = "Anna Bruno Celia David Edda Falk Greta Hugo Ines Jonas Karin Leon Mira Nils Olga Per Runa Sten Tilda Ulf".split()
LAST = "Reedmark Quillfeather Tarnhelm Oakwell Fennimore Brindlecot Askelund Vossberg Lindqvane Marrowby Hestvang Solvarr Drummel Kettleby Wrenfield Ostermoor Palgrave Thornbeck Yarrowson Eklundh".split()
TITLES = ["Engineering Manager", "Solution Architect", "Lead Developer", "Product Owner", "Software Engineer", "Head of Sales", "HR Business Partner", "Data Analyst", "Service Desk Manager", "Marketing Manager", "Principal Engineer", "Scrum Master", "Finance Manager", "Test Manager"]
LONG = "Vereinigte Süddeutsche Handels- und Logistikdienstleistungsgesellschaft für Straßengüterverkehr und Lagertechnik mbH & Co. KG"


def fill(db, today: dt.date | None = None) -> int:
    """Fills an empty database. -> number of companies"""
    today = today or dt.date.today()
    if db.execute("select count(*) from accounts").fetchone()[0]:
        raise SystemExit("This database is not empty. The example needs its own file.")
    ago = lambda n: (today - dt.timedelta(days=n)).isoformat()
    accounts = [("E01", "Northmoor Bank plc", "United Kingdom", "Banking", 8400, "northmoor.example"), ("E02", "Fjordhavn Systemer AS", "Norway", "Enterprise Software", 4200, "fjordhavn.example"),
                ("E03", "Brunnwald Versicherung AG", "Germany", "Financial Services", 2600, "brunnwald.example"), ("E04", "Skovlund Handel A/S", "Denmark", "E-commerce", 900, "skovlund.example"),
                ("E05", "Żółta Łódź Płatności S.A.", "Poland", "Payments", 1300, "zoltalodz.example"), ("E06", "Quillfeather Wealth Ltd", "United Kingdom", "Asset Management", 3100, "quillfeather.example"),
                ("E07", "Åkerbäck Media AB", "Sweden", "SaaS", 1150, "akerback.example"), ("E08", "Tindholm Marketplaces ApS", "Denmark", "Marketplaces", 780, "tindholm.example"),
                ("E09", "Pellworth Payments Ltd", "United Kingdom", "Payments", 640, "pellworth.example"), ("E10", "Rosenquarz Software GmbH", "Germany", "Enterprise Software", 1900, "rosenquarz.example"),
                ("E11", "Hvidsten Finans A/S", "Denmark", "Fintech", 1700, "hvidsten.example"), ("E12", LONG, "Germany", "E-commerce", 5600, "vsh-logistik.example")]
    with db:
        db.executemany("insert into accounts(id, name, country, sector, people, website, aliases) values (?,?,?,?,?,?,?)", [(*a, json.dumps(["VSH"] if a[0] == "E12" else [])) for a in accounts])
        db.execute("insert into sources(id, name, reader, address) values ('paper', 'The Example Paper', 'rss', 'https://paper.example/feed')")

    details, number = [], 0

    def signal(account, short, title, date, *, own=False, how="", sure="certain", words="", links=(), page="", answer="", **d) -> int:
        nonlocal number
        number += 1
        url = f"https://paper.example/{number}"
        db.execute("insert into signals(id, account_id, signal, title, link, published, source_id, how, sure, fits, proof, points) values (?,?,?,?,?,?,?,?,?,?,?,?)", (number, account, short, title, url, date, "paper" if own else None, how, sure, "", words, None))
        for x in links:
            db.execute("insert into proofs(signal_id, link, source_id) values (?,?,?)", (number, x, "paper"))
        if page:
            db.execute("insert into checks(signal_id, state) values (?,?)", (number, page))
        if answer:
            db.execute("insert into signal_reviews(signal_id, answer) values (?,?)", (number, answer))
        if not own:
            details.append({**{f: "" for f in import_people.CFG["signal_details"]["columns"]}, "signal_id": str(number), "account_id": account, "proof": "Page opened", "can_use": "Yes", "fits": "Yes", **{{"person_title": "title", "person_sure": "sure"}.get(k, k): v for k, v in d.items()}})
        return number

    with db:
        signal("E01", "Replacing an old system", "Northmoor Bank replaces its core payment system", ago(6), words="We will retire the current payment system and move all customers by the end of next year.", links=("https://trade.example/northmoor", "https://news.example/northmoor"), category="Platform modernisation",
               text="Northmoor Bank replaces its core payment system, built in Java, by the end of next year.", means="The old system has to be gone before the new one can carry customers.", ask="Which customer group moves first?",
               person="Edda Fennimore", person_title="Chief Technology Officer", person_sure="In the signal", why="They lead the change and are quoted in the article.")
        signal("E01", "Several open jobs", "11 open jobs for software engineers in Leeds", ago(12), category="Hiring", text="Northmoor Bank has 11 open jobs for software engineers in Leeds.")
        signal("E01", "Works with outside teams", "Northmoor names two engineering partners", ago(80), category="Partnership", text="Northmoor Bank works with two outside engineering teams on its mobile app.")
        signal("E01", "Takeover planned", "Northmoor Quarry buys a competitor", ago(9), text="Northmoor Quarry plans to buy a competitor.", answer="wrong company")
        signal("E01", "New app, website or portal", "Northmoor launches a new portal", ago(500), can_use="Too old", text="Northmoor Bank launched a new customer portal.")

        kinds = [("Move to the cloud", "Fjordhavn moves its billing to Azure"), ("Several open jobs", "Fjordhavn looks for 14 developers in Bergen"), ("New technology chief", "Fjordhavn names a new CTO"), ("AI project", "Fjordhavn tests AI for support tickets"),
                 ("New country or market", "Fjordhavn opens in Finland"), ("New credit", "Fjordhavn gets a new credit line"), ("Looks for contractors", "Fjordhavn asks for Kotlin contractors"), ("Problems with a system", "Fjordhavn invoices were late after an update")]
        for n in range(41):
            short, title = kinds[n % len(kinds)]
            signal("E02", short, title if n < 8 else f"{title}, update {n // 8}", ago(3 + n * 9) if n != 40 else "", own=n in (0, 1), how="Named by the source" if n < 2 else "", can_use="Closed" if n in (6, 14) else "Extra reason only" if n % 8 == 5 else "Yes", proof="Not opened yet" if n % 5 == 4 else "Page opened",
                   **({"person": "Sten Hestvang", "person_title": "Chief Technology Officer", "person_sure": "In the signal", "why": "Named as the new CTO in the article."} if n == 2 else {}))

        signal("E03", "New platform planned", "Brunnwald plant eine neue Plattform für Kundenportale", ago(10), text="Brunnwald plans a new platform for its customer portals.", means="They choose the technology in the next months.")

        signal("E05", "Open supplier list", "Żółta Łódź opens its supplier list for software work", "", text="Żółta Łódź Płatności opens its supplier list for software work.")
        signal("E05", "New platform planned", "Żółta Łódź: nowa platforma płatności", ago(-60), text="A new payment platform is planned.")
        signal("E06", "New technology chief", "Quillfeather names a new CTO", ago(15), text="Quillfeather Wealth has a new Chief Technology Officer.")
        signal("E07", "Rebuilding the software", "Åkerbäck bygger om sin plattform", ago(20), text="Åkerbäck Media rebuilds its publishing platform in React and Node.js.")
        signal("E08", "Two companies become one", "Tindholm and Lerkebo become one company", ago(18), text="Tindholm Marketplaces and Lerkebo become one company.")
        signal("E09", "Data project", "Pellworth builds a new data platform on Snowflake", ago(8), text="Pellworth Payments builds a new data platform on Snowflake.")
        signal("E10", "Jobs open for a long time", "Six developer jobs open for four months", ago(5), category="Hiring", text="Rosenquarz Software has six developer jobs open for four months.")
        signal("E11", "New standard software", "Hvidsten Finans replaces its loan software", ago(7), text="Hvidsten Finans replaces its loan software.")
        signal("E12", "Open tender", "<script>alert('headline')</script> Tender: warehouse software", ago(4), text="<script>alert('headline')</script> They ask for offers for new warehouse software.", means="Offers are open until the end of next month.")

    rows, count = [], 0

    def man(account, first, last, title, country="", *, mail="Verified", profile=True, **k):
        nonlocal count
        count += 1
        site = next(a[5] for a in accounts if a[0] == account)
        rows.append({"id": f"P{count:04d}", "account_id": account, "first": first, "last": last, "name": "", "title": title, "team": "", "level": "", "country": country or next(a[2] for a in accounts if a[0] == account), "linkedin": f"https://www.linkedin.com/in/invented-example-{count}" if profile else "",
                     "email": f"person{count}@{site}" if mail else "", "email_state": mail or "", "since": "", "may_write": "yes", "why_not": "", **k})

    for f, l, t in (("Edda", "Fennimore", "Chief Technology Officer"), ("Hugo", "Tarnhelm", "Chief Financial Officer"), ("Mira", "Oakwell", "Head of Software Engineering"), ("Per", "Brindlecot", "Head of Technology Procurement"), ("Olga", "Marrowby", "Chief Information Security Officer"),
                    ("Leon", "Kettleby", "Engineering Manager"), ("Ines", "Wrenfield", "Solution Architect"), ("Jonas", "Palgrave", "Lead Developer"), ("Greta", "Thornbeck", "Engineering Manager")):
        man("E01", f, l, t)
    man("E02", "Sten", "Hestvang", "Chief Technology Officer"); man("E02", "Runa", "Askelund", "Head of IT Procurement", mail="Unverified"); man("E02", "Nils", "Solvarr", "Head of Platform Engineering"); man("E02", "Tilda", "Ostermoor", "Head of Information Security", profile=False)
    for n in range(272):
        man("E02", FIRST[n % 20], f"{LAST[(n // 20 + n) % 20]}{'' if n < 200 else '-' + LAST[n % 20]}", TITLES[n % len(TITLES)], mail=("Verified", "Unverified", "")[n % 3])
    man("E04", "Karin", "Eklundh", "Head of Development")
    man("E05", "Łucja", "Żółkiewska-Błońska", "Chief Technology Officer", mail="Unverified"); man("E05", "Stanisław", "Śródecki", "IT Security Manager", mail=None)
    man("E06", "Celia", "Drummel", "Chief Technology Officer"); man("E06", "Bruno", "Yarrowson", "Chief Operating Officer")
    man("E07", "Göran", "Sjöström-Ek", "Chief Technology Officer"); man("E08", "Søren", "Møllegård", "Chief Technology Officer"); man("E08", "Falk", "Lindqvane", "Enterprise Architect", mail=None)
    man("E09", "David", "Vossberg", "Chief Information Officer"); man("E09", "Ulf", "Reedmark", "Head of Data Engineering")
    man("E10", "Jürgen", "Weißhaupt", "Head of Software Development"); man("E10", "Ines", "Größler", "Software Architect")
    man("E11", "Astrid", "Højbjerg", "Chief Technology Officer", may_write="no", why_not="Asked us not to write"); man("E11", "Mads", "Kjærgaard-Tarnhelm", "Head of IT Development")
    man("E12", "Maximilian-Alexander", "von Süderbrück-Straßenfels zu Hohenwaldeck", "Head of Digital Platforms, Warehouse Software and Logistics Applications for Central and Eastern Europe")

    contact = lambda account, kind, date="", what="", source="": {"account_id": account, "person": "", "kind": kind, "date": date, "what": what, "source": source}
    history = [contact("E01", "written", ago(200), "New year campaign", "lemlist"), contact("E02", "written", ago(140), "Cloud, wave 1", "lemlist"), contact("E06", "open deal", ago(30), "Mobile team, 4 people", "Pipedrive"), contact("E07", "client", ago(400), "Client since last year", "Pipedrive"),
               contact("E08", "colleague", "", "Robin Example", "Pipedrive"), contact("E09", "campaign", ago(3), "Data platforms, wave 2", "https://app.lemlist.example/campaigns/1"), contact("E10", "written", ago(20), "Open jobs, wave 1", "lemlist")]
    import_people.load(db, {"people": rows, "contacts": history, "signal_details": details, "blocks": [{"email": "gone@hvidsten.example", "linkedin": "", "kind": "", "value": "", "note": "Asked us not to write", "source": "Example"}]}, today.isoformat())
    _wrote(db, ago)
    company.refresh(db, today=today)
    return len(accounts)


def _wrote(db, ago) -> None:
    """Rosenquarz got seven emails in two campaigns: one person all four of the first and one of the second, another person two of four so far."""
    a, b = [dict(r) for r in db.execute("select * from people where account_id = 'E10' and email <> '' order by id limit 2")]
    texts = [("I saw that three jobs for backend engineers in Munich have been open since the summer.", "We build backend services for banks and online shops and own the delivery.", "Which of the three slows the team down most?"),
             ("Last month you opened a second warehouse.", "New places often mean new connections between systems.", "Is the link to the stock system done?"),
             ("One of our teams joined five payment providers for an online shop.", "It took them eleven weeks, with tests for each provider.", "Would a team like that help you, or is it a topic for next year?"),
             ("This is my last email about the open jobs.", "If the plans change, one line from you is enough.", "")]
    other = ("Your spring release adds two new countries.", "We could take the payment part of it as a separate project.", "Who decides which partner does that part?")
    sent = [(a, "cam_x1", "Open jobs, wave 1", "backend engineers", n, d) for n, d in enumerate((46, 41, 33, 20))] + [(b, "cam_x1", "Open jobs, wave 1", "backend engineers", n, d) for n, d in enumerate((30, 26))] + [(a, "cam_x2", "Leaders in retail", "plans for the spring", 0, 60)]
    with db:
        db.execute("delete from contacts where account_id = 'E10' and kind = 'written'")
        db.executemany("insert into plans(campaign_id, steps) values (?,?)", [("cam_x1", json.dumps([f"x1-{n}" for n in range(4)])), ("cam_x2", json.dumps([f"x2-{n}" for n in range(5)]))])
        db.executemany("insert into campaigns(id, name, status) values (?,?,?)", [("cam_x1", "Open jobs, wave 1", "running"), ("cam_x2", "Leaders in retail", "paused")])
        for n, (p, c, name, subject, step, days) in enumerate(sent):
            i, first, last, mail = f"example-{n}", p["first"], p["last"], p["email"].lower()
            db.execute("insert or ignore into contacts(account_id, person, kind, date, source) values ('E10',?,'written',?,'lemlist')", (mail, ago(days)))
            db.execute("insert into wrote(id, account_id, person, name, title, sender, subject, campaign, date) values (?,'E10',?,?,?,'Robin Example',?,?,?)", (i, mail, f"{first} {last}", p["title"], subject if not step else "Re: " + subject, name, ago(days)))
            db.execute("insert into touches(id, contact_id, campaign_id, lead_id, step, paused) values (?,?,?,?,?,?)", (i, p["id"], c, c + p["id"], f"{c[4:]}-{step}", int(c == "cam_x2")))
            db.execute("insert into letters(id, text) values (?,?)", (i, f"Hi {first},\n\n" + "\n\n".join(x for x in (texts[step] if c == "cam_x1" else other) if x)))
        for p, steps, c in ((a, 4, "cam_x1"), (b, 2, "cam_x1")):
            did = [{"_id": f"example-{n}", "what": "sent", "at": ago(d) + " 09:00:00", "step": s + 1, "way": "", "subject": "", "words": ""} for n, (q, k, _, _, s, d) in enumerate(sent) if q is p and k == c]
            did.append({"_id": "o" + p["id"], "what": "opened", "at": did[1]["at"][:10] + " 15:00:00", "step": 2, "way": "", "subject": "", "words": ""})
            db.execute("insert into campaign_people(campaign_id, lead_id, account_id, first, last, email, company, title, result, events, last_at) values (?,?,'E10',?,?,?,'Rosenquarz',?,?,?,?)", (c, c + p["id"], p["first"], p["last"], p["email"].lower(), p["title"], "opened", json.dumps(did), did[-1]["at"]))
