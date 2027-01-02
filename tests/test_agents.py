import collections
import datetime as dt
import os
import unittest

from agents import matcher, reader_ai, readers, searcher, store

DAY = dt.date(2026, 12, 29)


class FakeWeb:
    def __init__(self, pages): self.pages = pages
    def allowed(self, url): return "closed" not in url
    def get(self, url, **k):
        x = self.pages[url]
        if isinstance(x, Exception): raise x
        return x.encode(), None


def db():
    """Every test runs on SQLite, and on Postgres too when TEST_DATABASE_URL is set. That database is emptied each time, so never use a real one."""
    d = store.connect(os.environ.get("TEST_DATABASE_URL") or ":memory:")
    if os.environ.get("TEST_DATABASE_URL"):
        d.execute("truncate " + ", ".join(store.TABLES) + " restart identity")
    d.executemany("insert into accounts(id, name, country, sector, people) values (?,?,?,?,?)", [("A1", "Northmoor Bank plc", "United Kingdom", "Banking", 9000), ("A2", "Fjordkraft Pay AS", "Norway", "Payments", 700), ("A3", "Tide", "United Kingdom", "Fintech", 1500)])
    d.executemany("insert into sources(id, name, reader, address, account_id, country) values (?,?,?,?,?,?)", [("news", "Paper", "rss", "https://paper.example/feed", None, "United Kingdom"), ("own", "Own page", "rss", "https://northmoor.example/feed", "A1", "United Kingdom")])
    d.commit()
    return d


def feed(*titles, day="Mon, 28 Dec 2026 09:00:00 GMT"):
    return "<rss><channel>" + "".join(f"<item><title>{t}</title><link>https://paper.example/{i}</link><guid>{t}</guid><pubDate>{day}</pubDate></item>" for i, t in enumerate(titles)) + "</channel></rss>"


def go(d, general=feed(), own=feed()):
    r = searcher.run(d, web=FakeWeb({"https://paper.example/feed": general, "https://northmoor.example/feed": own}), today=DAY, workers=2, say=lambda *a, **k: None)
    return r, matcher.Matcher(d, DAY).run()


class Searching(unittest.TestCase):
    def test_words_in_seven_languages(self):
        for t, s in {"Nordbank ersetzt sein Kernbanksystem": "Replacing an old system", "Eira Pay byter affärssystem": "Replacing an old system", "Bank Morski wdraża nowy system ERP": "Replacing an old system", "Anna Reed appointed CTO at Northmoor": "New technology chief", "Uusi tietohallintojohtaja nimitetty": "New technology chief", "Kjeden kjøper opp nettbutikk for handel": "Takeover planned"}.items():
            self.assertIn(s, [x[0] for x in searcher.news(t, "")], t)

    def test_noise_is_left_out(self):
        for t in ("Northmoor wins award for its core banking replacement", "Northmoor opens a new branch", "Share buyback: Northmoor bank to acquire own shares"):
            self.assertEqual(searcher.news(t, ""), [], t)

    def test_real_kinds_of_headlines_that_were_missed_or_were_noise(self):
        first = lambda t: next((n for n, _ in searcher.news(t, "")), "")
        for t, s in {"Northmoor Bank names Anna Reed chief technology officer": "New technology chief", "Alder-sjef blir teknologidirektør i Nordkraft": "New technology chief", "Eira Groupille uusi teknologiajohtaja": "New technology chief", "Volker Alder steigt zum IT-Vorstand auf": "New technology chief", "Nowy szef IT w Banku Morskim": "New technology chief", "Bank Morski powołał nowego członka zarządu ds. technologii": "New technology chief",
                     "Bank Morski wymienia system centralny": "Replacing an old system", "Alder+Sohn transformiert IT auf SAP S/4HANA": "Replacing an old system", "Nordbank skifter kernebanksystem": "Replacing an old system", "Northmoor plans a ten-year process to consolidate its SAP landscape": "Replacing an old system", "Nordbank migriert in die Cloud": "Move to the cloud", "Eira avbryter IT-prosjekt etter to år": "Problems with a system",
                     "Eirabanken köper fintechbolaget Alder": "Takeover planned", "Grupa Morska przejmuje spółkę płatniczą Alder": "Takeover planned", "Retailer Northmoor opens new tech hub in Leeds": "New site or team", "Northmoor Insurance to invest £50m in digital technology": "Large change programme", "Alder: KI-Assistent im Einsatz": "AI project"}.items():
            self.assertEqual(first(t), s, t)
        for t in ("KSeF od 1 stycznia 2027 r. - zmiany dla firm", "Alder Capital raises $827m for third private credit fund", "Top AI agent companies for 2027", "Sprzedawca / Sprzedawczyni Działu Mięsnego w spółce", "Emil köper tio logistikfastigheter", "Störung beendet: Online-Banking wieder nutzbar für Kunden", "IT-Dienstleister Alder Aktie steigt", "Alder Bank India stock: demerger of its unit"):
            self.assertEqual(first(t), "", t)

    def test_a_notice_of_a_purchase_in_a_feed_is_a_tender(self):
        see = lambda t, end="20/01/2027": [x["signal"] for x in searcher.look({"reader": "rss", "kind": "Tenders"}, [dict(item="1", title=t, body=f"Published: 28/12/2026 11:33:00 | Response deadline (CET): {end} 12:00:00", link="l", published="2026-12-28", company="", country="")], {"x"}, DAY)[0]]
        for t in ("Udbud af Bilflådestyringssystem til Fjordstyrelsen", "Rammeavtale konsulenttjenester for IT- og organisasjonsutvikling", "Anskaffelse af fremtidens afregningssystem"): self.assertEqual(see(t), ["Open tender"], t)
        for t in ("Udbud af MR-skannere 3T", "Cyclotron, incl. associated door system", "Travaux de remise en état"): self.assertEqual(see(t), [], t)
        self.assertEqual(see("Anskaffelse af nyt IT-system", "20/12/2026"), [])

    def test_the_visits_come_all_day_long_and_near_their_time(self):
        now = dt.datetime(2026, 12, 29, 20, 10); hours = collections.Counter()
        for n in range(2400):
            at = dt.datetime.fromisoformat(searcher.turn(f"s{n}", now, 24)); hours[at.hour] += 1
            self.assertTrue(12 <= (at - now).total_seconds() / 3600 <= 36)
            self.assertEqual(dt.datetime.fromisoformat(searcher.turn(f"s{n}", at, 24)) - at, dt.timedelta(days=1))          # from then on always the same hour
        self.assertEqual(len(hours), 24); self.assertLess(max(hours.values()), 150)
        self.assertEqual(searcher.turn("x", now, 12), "2026-12-30T08:10:00")

    def test_a_news_search_without_an_answer_comes_once_a_week(self):
        s = {"account_id": None, "every_hours": 24, "find_count": 0, "read_count": 0, "address": "https://news.google.com/rss/search?q=x"}
        self.assertEqual([searcher.pause(s, False, True), searcher.pause({**s, "read_count": 4}, False, True), searcher.pause({**s, "address": "https://paper.example"}, False, True)], [168, 24, 24])

    def test_news_does_not_say_which_country_a_company_is_from(self):
        s = {"address": "https://news.google.com/rss/search?q=x", "country": "Austria", "reader": "rss", "account_id": None, "kind": "Web search"}
        self.assertEqual([searcher.home({**s, **x}) for x in ({}, {"address": "https://paper.example", "kind": "Trade press"}, {"kind": "Job adverts"}, {"reader": "ted", "kind": "Tenders"}, {"account_id": "A1"})], ["", "", "Austria", "Austria", "Austria"])
        self.assertEqual([readers.near(s), readers.near({**s, "country": "United Kingdom"})], ["Austria", ""])            # it still helps to tell two companies with one name apart

    def test_a_page_that_was_built_again_brings_no_old_news(self):
        page = lambda a, b: [dict(item=str(n), title=f"Northmoor Bank replaces its core banking system {n}", body="", link="l", published="", company="", country="") for n in range(a, b)]
        see = lambda items, known: len(searcher.look({"reader": "page", "kind": "News"}, items, known, DAY)[0])
        old = {str(n) for n in range(20)}
        self.assertEqual([see(page(0, 21), old), see(page(100, 120), old), see(page(0, 20), set())], [1, 0, 0])

    def test_what_a_source_does_not_show_any_more_is_forgotten_after_a_while(self):
        d = db(); self.addCleanup(d.close); go(d, feed("Northmoor opens a door")); src = d.execute("select source_id from seen").fetchone()[0]; put = lambda i, at: d.execute("insert into seen(source_id, item, first_at) values (?, ?, ?)", (src, i, at))
        put("gone long ago", "2026-01-01 00:00:00"); put("gone last month", "2026-12-01 00:00:00"); d.execute("update seen set first_at = '2026-01-01 00:00:00' where item = 'Northmoor opens a door'"); have = lambda: {r[0] for r in d.execute("select item from seen where source_id = ?", (src,))}
        again = lambda text: (d.execute("update sources set next_at = '1970-01-01'"), go(d, text)); again("<rss><channel></channel></rss>"); self.assertEqual(len(have()), 3)          # an empty page says nothing
        again(feed("Northmoor opens a door")); self.assertEqual(have(), {"Northmoor opens a door", "gone last month"})

    def test_what_the_rules_left_out_is_kept_to_look_at(self):
        d = db(); go(d); d.execute("update sources set next_at = ''"); go(d, feed("Nordbank and its CTO talk about the year", "Football club wins again"))
        self.assertEqual([tuple(r) for r in d.execute("select title, source from left_out")], [("Nordbank and its CTO talk about the year", "Paper")])

    def test_retired_sources_rest_and_no_search_is_too_long(self):
        import json, re, urllib.parse
        d = db(); self.assertEqual(searcher.retire(d, ["news", "not here"]), 1); self.assertEqual(searcher.retire(d, ["news"]), 0); self.assertEqual(d.execute("select count(*) from sources where active = 0").fetchone()[0], 1)
        c = json.loads((store.ROOT / "config" / "sources.json").read_text()); self.assertFalse({r[0] for r in c["sources"]} & set(c["retired"])); self.assertEqual(len({r[0] for r in c["sources"]}), len(c["sources"]))
        for r in c["sources"]:
            if "news.google" in r[3]: self.assertLessEqual(len(re.findall(r"[^\W_]+", urllib.parse.unquote_plus(re.search("q=([^&]*)", r[3])[1]))), 30, r[1])

    def test_a_headline_that_says_the_opposite_is_no_signal(self):
        for title in ("Northmoor Bank has no plans to replace its legacy systems", "Northmoor Bank scraps plan to replace core banking system", "Northmoor Bank cancels ERP implementation", "Northmoor drops plan to acquire fintech Harbourlight", "Northmoor denies talks to acquire fintech Harbourlight",
                      "Nordlicht stoppt Einführung von SAP S/4HANA", "Fjordbanken skrotar införandet av nytt affärssystem", "Bank Morski rezygnuje z wymiany systemu ERP", "Northmoor Bank brings outsourced IT back in-house", "Former Northmoor Bank CIO appointed chair of a museum",
                      "Northmoor Bank raises £20 million for children's charity", "Northmoor Bank raises interest rates to 4.5% - £2 million savers benefit", "Northmoor raises full-year profit forecast to £40 million", "Harbourlight launches $16 per share tender offer for software group"):
            self.assertEqual(searcher.news(title, ""), [], title)
        for title, signal in (("Northmoor Bank replaces its legacy core banking system", "Replacing an old system"), ("Northmoor drops Volta for a new ERP implementation", "Replacing an old system"), ("Nordlicht schließt Umstellung auf S/4HANA ab", "Replacing an old system"), ("Northmoor Bank stoppt IT-Projekt nach Panne", "Problems with a system"), ("Northmoor CIO steps down after halted ERP project", "Leader leaves"),
                              ("Northmoor hires former Volta executive as CTO", "New technology chief"), ("Former Volta CTO joins Northmoor as new CIO", "New technology chief"), ("Forecasting software startup Harbourlight raises €5 million", "New money from investors"), ("Northmoor Bank moves from in-house to outsourced IT", "Works with outside teams"), ("Council starts tender for new IT system", "Purchase in planning")):
            self.assertEqual([s for s, _ in searcher.news(title, "")], [signal], title)

    def test_an_advert_that_turns_suppliers_away_is_no_signal(self):
        found = lambda key, body: bool(searcher.in_body(searcher.J[key], body))
        for body in ("Vi sköter rekryteringen internt och undanber oss därför kontakt från externa leverantörer.", "We do not accept CVs from external agencies.", "No external agencies please.", "Bakgrundskontroll görs i samarbete med en extern leverantör.", "Vi modtager ikke henvendelser fra eksterne konsulenter.", "Nie współpracujemy z zewnętrznymi firmami rekrutacyjnymi."):
            self.assertFalse(found("outside", body), body)
        for body in ("You will not only build software but also coordinate external suppliers.", "Du steuerst externe Dienstleister. Bitte keine Anfragen von Personalberatern.", "You work with external development teams in Poland. We do not accept CVs from external agencies."):
            self.assertTrue(found("outside", body), body)                                # only the sentence itself counts
        self.assertFalse(found("old_system", "A modern stack, no mainframe, no COBOL.")); self.assertTrue(found("old_system", "We migrate from our legacy mainframe to the cloud."))

    def test_a_wish_for_the_person_is_not_a_signal(self):
        ad = lambda b: [dict(item="1", title="Senior Software Engineer", body=b, link="l", published="2026-12-20", company="", country="", place="London")]
        self.assertEqual([x["signal"] for x in searcher.jobs(ad("You have experience replacing legacy systems."), DAY)], [])
        self.assertEqual([x["signal"] for x in searcher.jobs(ad("This team is replacing our legacy platform by 2028."), DAY)], ["Replacing an old system"])

    def test_jobs_outside_our_markets_do_not_count(self):
        ads = [dict(item=str(n), title="Software Engineer", body="", link="l", published="2026-09-01", company="", country="", place="São Paulo, Brazil") for n in range(4)]
        self.assertEqual(searcher.jobs(ads, DAY), [])

    def test_a_new_address_reaches_sources_that_are_there_already(self):
        d = db(); d.execute("insert into sources(id, name, reader, address, last_at, last_state, next_at, read_count) values ('s', 'S', 'rss', 'https://old.example', '2026-12-29', 'read', '2027-01-05', 4)"); d.commit()
        rows = [["s", "S", "rss", "https://new.example", "", "", 24], ["nobody", "N", "rss", "https://n.example", "", "", 24]]
        self.assertEqual((searcher.moved(d, rows), searcher.moved(d, rows)), (1, 0))
        self.assertEqual(tuple(d.execute("select address, last_at, next_at, read_count from sources where id = 's'").fetchone()), ("https://new.example", None, "1970-01-01", 4))

    def test_a_new_rhythm_reaches_sources_that_are_there_already(self):
        d = db()
        d.execute("update sources set every_hours = 24, last_at = '2026-12-29T12:00:00', next_at = '2026-12-30T12:00:00', last_state = 'read'")
        d.execute("update sources set last_state = 'failed: Timeout' where id = 'own'")
        row = lambda i: tuple(d.execute("select every_hours, next_at from sources where id = ?", (i,)).fetchone())
        rows = [["news", "Paper", "rss", "x", "", "", 12], ["own", "Own page", "rss", "y", "", "", 12], ["gone", "Not here", "rss", "z", "", "", 12]]
        self.assertEqual(searcher.rhythm(d, rows), 2)
        self.assertEqual(row("news"), (12, "2026-12-30T00:00:00"))
        self.assertEqual(row("own"), (12, "2026-12-30T12:00:00"))                     # it failed, so its longer wait stays
        self.assertEqual(searcher.rhythm(d, rows), 0)
        self.assertEqual(searcher.rhythm(d, [["news", "Paper", "rss", "x", "", "", 168]]), 1)
        self.assertEqual(row("news"), (168, "2026-12-30T00:00:00"))                   # a longer wait counts from the next visit

    def test_the_log_says_what_is_due(self):
        d = db()
        d.execute("update sources set next_at = '2026-12-30T07:00:00', last_at = '2026-12-29T07:00:00' where id = 'news'")
        d.execute("update sources set next_at = '2026-12-30T20:00:00' where id = 'own'")
        a = searcher.line(d, dt.datetime(2026, 12, 30, 8))
        self.assertEqual((a["active"], a["due now"], a["due in 6 hours"], a["due in 24 hours"], a["next"], a["last read"], a["rhythm"]), (2, 1, 1, 2, "2026-12-30T20:00:00", "2026-12-29T07:00:00", {"24 h": 2}))

    def test_nothing_is_read_twice(self):
        d = db(); g = feed("Northmoor Bank replaces its core banking system")
        go(d, g); d.execute("update sources set next_at = '1970-01-01'")
        self.assertEqual(go(d, g)[0]["finds"], 0)

    def test_searches_on_a_shy_site_are_spread_over_the_day(self):
        d = db(); d.executemany("insert into sources(id, name, reader, address) values (?,?,?,?)", [(f"g{n}", "g", "rss", f"https://news.google.com/rss/search?q={n}") for n in range(100)])
        self.assertEqual(len(searcher.due(d, "2026-12-29", 5000)), searcher.CFG["per_run"]["news.google.com"] + 2)

    def test_a_no_is_respected_and_the_rest_goes_on(self):
        d = db(); r, _ = go(d, readers.Refused("answered 403"), feed("Northmoor Bank replaces its core banking system"))
        self.assertEqual((r["sources that said no"], r["finds"]), (1, 1))


class Matching(unittest.TestCase):
    def one(self, d): return [tuple(r) for r in d.execute("select account_id, signal, sure from signals")]

    def test_own_page_is_certain(self):
        d = db(); go(d, own=feed("We are replacing our core banking system"))
        self.assertEqual(self.one(d), [("A1", "Replacing an old system", "certain")])

    def test_name_in_a_headline(self):
        d = db(); go(d, feed("Northmoor Bank replaces its core banking system"))
        self.assertEqual(self.one(d), [("A1", "Replacing an old system", "likely")])

    def test_unknown_company_waits_for_the_reader(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        self.assertEqual(d.execute("select state from finds").fetchone()[0], "needs reader")

    def test_company_named_by_the_source_becomes_a_new_account(self):
        d = db(); d.execute("insert into finds(source_id, item, title, company, company_country, signal) values ('news','x','New case system','Stadt Musterfeld','Germany','Open tender')")
        matcher.Matcher(d, DAY).run()
        self.assertEqual(tuple(d.execute("select name, sector, state from accounts where id = 'N00001'").fetchone()), ("Stadt Musterfeld", "Public Sector", "new: fill in details"))

    def test_same_fact_from_two_places_is_one_signal(self):
        d = db(); go(d, feed("Northmoor Bank replaces its core banking system"), feed("We are replacing our core banking system"))
        self.assertEqual(len(self.one(d)), 1)

    def test_an_ordinary_word_is_not_a_company(self):
        d = db(); go(d, feed("Tide turns as banks replace core banking systems"))
        self.assertEqual(self.one(d), [])

    def test_the_reader_must_prove_it(self):
        t = "Quillfeather said on Monday it will replace its core banking system by 2028."
        ok = dict(useful=True, company="Quillfeather", country="", signal="Replacing an old system", exact_words="it will replace its core banking system")
        self.assertEqual(reader_ai.check(ok, t), "")
        self.assertTrue(reader_ai.check({**ok, "exact_words": "it hired 300 consultants last year"}, t))
        self.assertTrue(reader_ai.check({**ok, "company": "Northmoor"}, t))

    def test_reader_sends_it_back_to_the_matcher(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        reader_ai.run(d, ask=lambda t, k: dict(useful=True, company="Quillfeather", country="United Kingdom", signal="Replacing an old system", exact_words="replaces its core banking system"), key="test")
        matcher.Matcher(d, DAY).run()
        self.assertEqual(tuple(d.execute("select a.name, s.sure, s.how from signals s join accounts a on a.id = s.account_id").fetchone()), ("Quillfeather", "likely", "Named by the AI Reader, not in the database yet"))

    def test_a_new_company_from_the_news_does_not_get_the_country_of_the_paper(self):
        for said, want in (("", ("", "unknown")), ("Germany", ("Germany", "unknown")), ("Japan", None)):
            d = db(); go(d, feed("Quillfeather replaces its core banking system")); self.answers(d, country=said); matcher.Matcher(d, DAY).run()
            r = d.execute("select a.country, s.fits from signals s join accounts a on a.id = s.account_id where a.name = 'Quillfeather'").fetchone(); self.assertEqual(r and tuple(r), want)

    def test_the_country_of_the_paper_still_tells_two_companies_apart(self):
        d = db(); d.execute("insert into accounts(id, name, country, sector, people) values ('A4', 'Northmoor Bank', 'Germany', 'Banking', 8000)"); d.commit()
        go(d, feed("Northmoor Bank replaces its core banking system")); self.assertEqual([r[0] for r in self.one(d)], ["A1"])

    def test_a_software_company_about_its_own_product_is_no_need(self):
        d = db(); d.execute("update accounts set sector = 'SaaS' where id = 'A1'"); d.commit()
        _, n = go(d, own=feed("Alder: KI-Assistent im Einsatz", "We are replacing our core banking system")); self.assertEqual((self.one(d), n["a software company about its own product, dropped"]), ([], 2))
        self.assertEqual({tuple(r) for r in d.execute("select state, note from finds")}, {("dropped", matcher.VENDOR)})
        d = db(); go(d, own=feed("We are replacing our core banking system")); self.assertEqual(len(self.one(d)), 1)               # a bank that says so means itself

    def test_a_supplier_that_names_a_software_company_is_no_need_but_its_adverts_are(self):
        d = db(); d.execute("update accounts set sector = 'SaaS' where id = 'A1'"); d.execute("update sources set kind = 'Software suppliers' where id = 'news'"); d.commit()
        go(d, feed("Northmoor Bank replaces core banking system in weeks")); self.assertEqual(self.one(d), [])
        self.answers(d, company="Northmoor Bank"); matcher.Matcher(d, DAY).run(); self.assertEqual(self.one(d), [])                   # not by the way around the Reader either
        d.execute("update sources set reader = 'greenhouse' where id = 'own'"); d.execute("insert into finds(source_id, item, title, signal) values ('own', 'j', 'A job advert names an old system', 'Replacing an old system')"); d.commit()
        matcher.Matcher(d, DAY).run(); self.assertEqual(self.one(d), [("A1", "Replacing an old system", "certain")])

    def test_first_ai_answers_are_corrected_once(self):
        d = db()
        d.execute("insert into finds(id, source_id, item, title, company, signal, state, tries) values (1,'news','x','t','Quillfeather','Open tender','matched',2), (2,'news','y','t','Quillfeather','Open tender','matched',1)")
        d.execute("insert into signals(account_id, signal, title, find_id, sure, points, saved_at) values ('A1','Open tender','t',1,'certain',40,'2026-12-29 19:52:10'), ('A1','Open tender','t',2,'certain',40,'2026-12-29 19:52:10')"); d.commit()
        for _ in range(2): matcher.Matcher(d, DAY).run()
        self.assertEqual([(r[0], round(r[1])) for r in d.execute("select sure, points from signals order by id")], [("likely", 26), ("certain", 40)])

    def answers(self, d, **k):
        a = dict(useful=True, company="Quillfeather", country="", signal="Replacing an old system", exact_words="replaces its core banking system")
        return reader_ai.run(d, ask=lambda t, key: {**a, **k}, key="test")

    def test_a_fact_that_is_already_there_is_not_paid_for_twice(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        d.execute("insert into finds(source_id, item, title, signal, state) select source_id, item, title, 'Move to the cloud', 'matched' from finds")
        self.assertEqual(self.answers(d, signal="Move to the cloud")["dropped"], 1)
        self.assertEqual(self.answers(d)["read"], 0)

    def test_a_trial_shows_answers_and_saves_nothing(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        before = [tuple(r) for r in d.execute("select * from finds")]
        a = dict(useful=True, company="Quillfeather", country="", signal="Replacing an old system", exact_words="replaces its core banking system")
        got = list(reader_ai.trial(d, 5, ask=lambda t, key: a, key="test"))
        self.assertEqual([(g["company"], g["verdict"]) for g in got], [("Quillfeather", "to the Matcher")])
        self.assertEqual([tuple(r) for r in d.execute("select * from finds")], before)

    def test_a_broken_answer_is_tried_three_times(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        def broken(t, key): raise ValueError("not the form")
        got = [reader_ai.run(d, ask=broken, key="test")["no answer"] for _ in range(4)]
        self.assertEqual((sum(got), got[-1]), (2, 0))                                                  # the Matcher's own look counts as the first try


class Storing(unittest.TestCase):
    def test_words_that_postgres_says_differently(self):
        self.assertEqual(store.for_postgres("insert or ignore into seen(source_id, item) values (?, ?)"), "insert into seen(source_id, item) values (%s, %s) on conflict do nothing")
        self.assertIn("like 'N%%'", store.for_postgres("select 1 from accounts where id like 'N%'"))
        self.assertIn("interval '15 minutes'", store.for_postgres("select datetime('now', '-15 minutes')"))

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs a Postgres database for tests")
    def test_moving_keeps_every_row_and_new_rows_get_new_numbers(self):
        new = db(); new.execute("truncate " + ", ".join(store.TABLES) + " restart identity"); old = store.connect(":memory:")
        old.execute("insert into accounts(id, name) values ('A1', ?)", ("Northmoor\x00 Bank",)); old.execute("insert into sources(id, name, reader, address) values ('s', 'Paper', 'rss', 'x')")
        old.execute("insert into finds(id, source_id, item, title, signal) values (7, 's', 'i', 't', 'Open tender')"); old.commit()
        self.assertEqual({k: v for k, v in store.move(old, new).items() if v}, {"accounts": 1, "sources": 1, "finds": 1, "touched": 1})
        self.assertEqual(new.execute("insert into finds(source_id, item, title, signal) values ('s', 'j', 't', 'Open tender') returning id").fetchone()["id"], 8)
        with self.assertRaises(SystemExit): store.move(old, new)

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs a Postgres database for tests")
    def test_two_runs_do_not_work_at_the_same_time(self):
        a, b = db(), store.connect(os.environ["TEST_DATABASE_URL"])
        self.assertEqual((a.only_run(), b.only_run()), (True, False))
        a.close(); b.close()


if __name__ == "__main__":
    unittest.main()
