import http.client
import http.server
import json
import re
import shutil
import subprocess
import threading
import unittest

import serve
from engine import dashboard, polish

FOLDER = polish.HERE / "config" / "polish"
SAY = "const {make} = require(process.argv[1]), i = JSON.parse(require('fs').readFileSync(0)), say = make(i.words); console.log(JSON.stringify(i.ask.map(s => say(s))))"


def say(*ask, words=None):
    r = subprocess.run(["node", "-e", SAY, str(polish.HERE / "dashboard/assets/polish.js")], input=json.dumps({"words": words or polish.WORDS, "ask": ask}), capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


class Words(unittest.TestCase):
    def test_every_name_in_the_polish_is_in_the_english_and_every_number_has_its_forms(self):
        for en, pl in polish.WORDS.items():
            have = re.findall(r"\{(\w+)\}", en); self.assertEqual(len(have), len(set(have)), en)
            for name, forms in re.findall(r"\{(\w+)(?::([^}]*))?\}", pl):
                self.assertIn(name, have, en); self.assertRegex(name, r"^[ntxyd]\d?$", en)
                if forms: self.assertEqual(name[0], "n", en); self.assertIn(forms.count("|"), (2, 3), en)

    def test_a_text_has_the_same_polish_in_every_file(self):
        seen = {}
        for f in sorted(FOLDER.glob("*.json")):
            for en, pl in json.loads(f.read_text()).items(): self.assertEqual(seen.setdefault(en, pl), pl, f"{f.name}: {en}")

    def test_the_menu_is_there_in_polish(self):
        names = [dashboard.FLOW["room"]["name"], *(s["name"] for s in dashboard.FLOW["steps"]), *(t for s in (*dashboard.FLOW["steps"], dashboard.FLOW["book"], dashboard.FLOW["room"]) for _, t in s["pages"])]
        self.assertEqual([n for n in [*names, *(g[0] for g in dashboard.GROUPS.values()), *dashboard.score.CFG["signals"]] if n not in polish.WORDS], [])


@unittest.skipUnless(shutil.which("node"), "needs Node")
class Saying(unittest.TestCase):
    def test_numbers_choose_the_right_form(self):
        self.assertEqual(say(*(f"{n} people" for n in (1, 2, 5, 12, 22, 112, "1,204"))), ["1 osoba", "2 osoby", "5 osób", "12 osób", "22 osoby", "112 osób", "1\u00a0204 osoby"])
        self.assertEqual(say("12.3 points today", "4,200", "0.5"), ["12,3 punktu dziś", "4\u00a0200", "0,5"])

    def test_what_the_stream_on_the_start_page_says(self):
        """Several sentences stand in one text there. When one of them has no Polish, all of it stays English."""
        self.assertEqual(say("64 signals found today in 18 runs. Of these, 25 fit us. 16 came from the AI web search.", "6.7% of the companies with a signal. The engine looks again every hour.", "1,290 messages sent. 1 person waits for the first one.", "4.1% of the people we wrote to. 2 answers are still open.", "3.0 signals for each company."),
                         ["Dziś znaleziono 64 sygnały w 18 przebiegach. Z tego do nas pasuje 25. Z wyszukiwania AI: 16.", "6,7% firm z sygnałem. Silnik sprawdza je co godzinę.", "Wysłano 1\u00a0290 wiadomości. Na pierwszą czeka 1 osoba.", "4,1% osób, do których napisano. 2 odpowiedzi są nadal otwarte.", "3,0 sygnały na firmę."])

    def test_dates(self):
        self.assertEqual(say("31 December 2026", "5 Jan 2027, 14:05", "December 2026", "Feb", "Friday 25 December", "31 December 2026, 16:51 UTC"), ["31 grudnia 2026", "5 sty 2027, 14:05", "grudzień 2026", "lut", "piątek, 25 grudnia", "31 grudnia 2026, 16:51 UTC"])

    def test_the_words_of_somebody_else_stay_whole(self):
        """'to' once became 'do' in every sentence, because {t} to {t2} took anything."""
        for s in ("We move all customers to the cloud.", "Every reason to stay (3)", "Northmoor Bank replaces its core system", "Head of Sales", "Ready, and nothing else to say", "The answer is yes. No idea.", "Hi Anna,"): self.assertEqual(say(s), [None], s)

    def test_parts_that_stand_together(self):
        self.assertEqual(say("Banking, United Kingdom, 8,400 people,", "Edda Fennimore, Poland", "Found since yesterday. 3 companies are ready to write to.", "Ready to send (1)", ", in the future"),
                         ["Bankowość, Wielka Brytania, 8\u00a0400 osób,", "Edda Fennimore, Polska", "Znalezione od wczoraj. 3 firmy gotowe do kontaktu.", "Gotowe do wysyłki (1)", ", w przyszłości"])

    def test_two_spellings_in_one_line(self):
        self.assertEqual(say("1 dog waits", "2 dogs wait", words={"{n} [dog waits|dogs wait]": "{n} {n:pies czeka|psy czekają|psów czeka}"}), ["1 pies czeka", "2 psy czekają"])


class Switch(unittest.TestCase):
    def setUp(self):
        self.site = serve.Site("a long password", lambda: {}, draw=lambda *a: dashboard.bar("/").join(("<!DOCTYPE html>\n<html lang=\"en-GB\">\n<head>\n<script>1</script></head><body>", "</body></html>")))
        self.site.companies = lambda *a: (200, {"Content-Type": "text/html; charset=utf-8"}, b"<html lang=\"en-GB\"><head></head></html>")
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(self.site)); self.port = s.server_address[1]
        threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        self.ticket = "ticket=" + self.site.ticket()

    def ask(self, path, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10); c.request("GET", path, headers=headers); r = c.getresponse(); body = r.read().decode(); c.close(); return r.status, dict(r.getheaders()), body

    def test_a_press_keeps_the_page_and_its_filters(self):
        host = f"127.0.0.1:{self.port}"; code, h, _ = self.ask("/language?to=pl", Referer=f"http://{host}/signals?group=ai&page=2")
        self.assertEqual((code, h["Location"]), (303, "/signals?group=ai&page=2")); self.assertIn("language=pl;", h["Set-Cookie"])
        self.assertIn("Max-Age=0", self.ask("/language?to=en")[1]["Set-Cookie"])
        for bad in ("https://other.example/x", f"http://{host}//other.example", "", "javascript:x"): self.assertEqual(self.ask("/language?to=pl", Referer=bad)[1]["Location"], "/", bad)

    def test_only_a_page_in_polish_gets_the_words(self):
        for path in ("/", "/companies"):
            self.assertNotIn("polish.js", self.ask(path, Cookie=self.ticket)[2])
            _, h, page = self.ask(path, Cookie=self.ticket + "; language=pl"); self.assertIn('<html lang="pl">', page); self.assertIn("<head>\n" + polish.TAG, page)
        self.assertIn(">PL</b>", self.ask("/", Cookie=self.ticket + "; language=pl")[2]); self.assertIn(">EN</b>", self.ask("/", Cookie=self.ticket)[2])
        h = self.ask("/", Cookie=self.ticket + "; language=pl")[1]; self.assertIn("' 'self';", h["Content-Security-Policy"].split("style-src")[0]); self.assertNotIn("'self'", self.ask("/", Cookie=self.ticket)[1]["Content-Security-Policy"].split("style-src")[0])

    def test_the_words_stand_behind_the_password_and_the_login_is_polish_without_them(self):
        self.assertEqual(self.ask(polish.ADDRESS)[0], 401); self.assertEqual(self.ask("/assets/polish.js")[0], 303)
        code, h, js = self.ask(polish.ADDRESS, Cookie=self.ticket); self.assertEqual(code, 200); self.assertIn("javascript", h["Content-Type"]); self.assertIn("Do kontaktu", js); self.assertNotIn("/*WORDS*/", js)
        page = self.ask("/", Cookie="language=pl")[2]; self.assertIn(">Hasło<", page); self.assertNotIn("polish.js", page); self.assertNotIn("Password<", page)
        self.assertIn(">Password<", self.ask("/")[2])
