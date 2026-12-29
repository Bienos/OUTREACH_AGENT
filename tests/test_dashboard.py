import json
import re
import unittest

from engine import dashboard

from .test_agents import DAY, db, feed, go


class Page(unittest.TestCase):
    def setUp(self):
        self.d = db()
        go(self.d, feed("Northmoor Bank replaces its core banking system", "Quillfeather replaces its core banking system"), feed("We are moving to the cloud with a new cloud migration programme </script><b>"))

    def test_numbers_come_from_the_database(self):
        n = dashboard.numbers(self.d, DAY, {})
        saved = self.d.execute("select count(*) from signals where source_id is not null").fetchone()[0]
        self.assertGreater(saved, 0)
        self.assertEqual((len(n["signals"]), sum(n["fits"].values()), n["trust"]["link"]), (saved, saved, saved))
        self.assertEqual((n["finds"]["reader"], n["sources"]["read"], n["trust"]["reviewed"]), (1, 2, 0))
        self.assertEqual(n["trust"]["company"], sum(s["sure"] == "certain" for s in n["signals"]))

    def test_the_reader_is_only_on_with_a_key_and_a_limit(self):
        say = lambda **env: dashboard.numbers(self.d, DAY, env)["stages"]["reader"]["say"]
        self.assertEqual([say(), say(ANTHROPIC_API_KEY="x", READER_LIMIT="0"), say(ANTHROPIC_API_KEY="x")], ["Off, needs a key", "Off", "On"])

    def test_a_headline_cannot_break_the_page(self):
        self.d.execute("update signals set title = '</script><script>alert(1)</script>'")
        html = dashboard.page(self.d, today=DAY, env={})
        self.assertEqual(html.count("</script>"), 1)
        self.assertNotIn("assets/", re.sub(r"base64,[A-Za-z0-9+/=]+", "", html))
        self.assertIn("alert(1)", json.loads(re.search(r"const D = (.*);\n", html)[1])["signals"][0]["title"])

    def test_why_a_source_was_not_read(self):
        for state, want in {"read": "read", "said no: robots.txt says no": "no", "said no: news.example asked us to slow down": "no", "failed: HTTPError 404 Client Error": "failed"}.items():
            self.assertEqual(dashboard.source_state(state, "2026-12-29")[0], want)
        self.assertEqual(dashboard.source_state("", None)[0], "never")


if __name__ == "__main__":
    unittest.main()
