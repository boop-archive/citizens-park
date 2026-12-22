"""The council's page by way of the small program in Sydney (parkbot/sydney.py and supabase/)."""

import json
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from parkbot import config as config_module
from parkbot import fetch, sydney, watchdog
from parkbot.config import ConfigError
from parkbot.store import State

from .helpers import CONFIG_FILE, ROOT, load_config, october_html, october_store
from .test_cli import FakeWorld

MELBOURNE = ZoneInfo("Australia/Melbourne")
URL = "https://example.supabase.co/functions/v1/council-page?forceFunctionRegion=ap-southeast-2"
KEY = "sb_publishable_example-key_1"
SETTINGS = f'sydney_url = "{URL}"\nsydney_key = "{KEY}"\n'


def answer(visited_at: str | None = "2026-11-19T19:17:05.123+00:00", **changes) -> str:
    """What the program says after a good visit, made at 6:17 AM on Fri 20 Nov in Melbourne."""
    said = {"day": "2026-11-20", "visited_at": visited_at, "status": 200, "problem": None, "html": october_html()}
    return json.dumps({**said, **changes})


REFUSED = answer(status=403, problem="the council's website answered 403", html=None)


class UnpackTest(unittest.TestCase):
    def test_the_page_and_when_it_was_read(self):
        html, read_at = sydney.unpack(answer(), MELBOURNE)
        self.assertEqual(html, october_html())
        self.assertEqual(read_at.isoformat(timespec="minutes"), "2026-11-20T06:17+11:00")

    def test_a_visit_that_came_to_nothing(self):
        with self.assertRaisesRegex(sydney.SydneyError, "^asked from Sydney, the council's website answered 403$"):
            sydney.unpack(REFUSED, MELBOURNE)
        with self.assertRaisesRegex(sydney.SydneyError, "the page came back empty"):
            sydney.unpack(answer(html=""), MELBOURNE)

    def test_an_answer_that_makes_no_sense(self):
        no_time = (answer(visited_at=None), answer(visited_at="yesterday"), answer(visited_at="2026-11-20T06:17:05"))
        for words in ("", "<h1>Just a moment...</h1>", "[]", "null", '"words"', "{}", *no_time):
            with self.subTest(words=words[:60]), self.assertRaisesRegex(sydney.SydneyError, "makes no sense"):
                sydney.unpack(words, MELBOURNE)


class ConfigTest(unittest.TestCase):
    def config_with(self, lines: str):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            text = CONFIG_FILE.read_text(encoding="utf-8")
            path.write_text(text.replace("[council]\n", f"[council]\n{lines}", 1), encoding="utf-8")
            return config_module.load(path)

    def test_the_address_and_its_key(self):
        plain = config_module.load(CONFIG_FILE)
        self.assertEqual((plain.sydney_url, plain.sydney_key), ("", ""))
        config = self.config_with(SETTINGS)
        self.assertEqual((config.sydney_url, config.sydney_key), (URL, KEY))
        with self.assertRaisesRegex(ConfigError, "council.sydney_url needs council.sydney_key"):
            self.config_with(f'sydney_url = "{URL}"\n')

    def test_a_secret_key_is_refused(self):
        # config.toml is public, so only the key that is made for the public may stand in it.
        for key in ("sb_secret_example", "a-secret", "sb_publishable_a\\nb"):
            with self.subTest(key=key), self.assertRaisesRegex(ConfigError, "Never put a secret key here"):
                self.config_with(f'sydney_url = "{URL}"\nsydney_key = "{key}"\n')


class RealFilesTest(unittest.TestCase):
    """The program's code and config.toml have to agree. These fail when one is changed without the other."""

    def setUp(self):
        self.config = config_module.load(ROOT / "config.toml")
        self.code = (ROOT / "supabase" / "functions" / "council-page" / "index.ts").read_text(encoding="utf-8")

    def constant(self, name: str) -> str:
        found = re.search(rf'^const {name} = "([^"]+)";$', self.code, re.MULTILINE)
        self.assertIsNotNone(found, f"index.ts no longer says what {name} is")
        return found.group(1)

    def test_it_visits_the_page_and_gives_the_name_in_config_toml(self):
        self.assertEqual(self.constant("PAGE"), self.config.council_url)
        self.assertEqual(self.constant("NAME"), self.config.user_agent)

    def test_it_is_asked_to_run_where_it_insists_on_running(self):
        self.assertEqual(self.constant("SYDNEY"), "ap-southeast-2")
        if self.config.sydney_url:
            self.assertTrue(self.config.sydney_url.endswith("/council-page?forceFunctionRegion=ap-southeast-2"))


class RunTest(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.folder = Path(self._folder.name)
        self.world = FakeWorld(self.folder)
        self.world.council_html = answer()
        self.configure(SETTINGS)

    def configure(self, lines: str) -> None:
        text = CONFIG_FILE.read_text(encoding="utf-8")
        (self.folder / "config.toml").write_text(text.replace("[council]\n", f"[council]\n{lines}", 1), encoding="utf-8")

    def run_at(self, now: str, **extra) -> None:
        self.assertEqual(self.world.run(now, post="never", config=str(self.folder / "config.toml"), **extra), 0)

    def asked(self) -> list[tuple[str, dict]]:
        return [(url, kwargs) for url, kwargs in self.world.fetches if "open-meteo" not in url]

    def last_checked(self) -> str:
        return json.loads((self.folder / "site" / "data.json").read_text(encoding="utf-8"))["council"]["lastReadAt"]

    def test_the_program_is_asked_and_not_the_councils_website(self):
        self.run_at("2026-11-20T06:20")
        ((url, kwargs),) = self.asked()
        self.assertEqual((url, kwargs["headers"]), (URL, {"apikey": KEY}))
        self.assertIn("Council page: read from Sydney on Fri 20 Nov, 6:17 AM, covers up to 31 October", self.world.said())
        self.assertEqual(self.world.state().council_failures, 0)
        page = (self.folder / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn("This page reads the council's page once a day.", page)

    def test_last_checked_is_when_the_program_read_the_page(self):
        self.run_at("2026-11-20T06:20")
        saved = (self.folder / "data" / "council.json").read_text(encoding="utf-8")
        self.assertEqual(self.last_checked(), "2026-11-20T06:17+11:00")
        # The afternoon's run gets the same copy, so there is nothing new to say or to save.
        self.run_at("2026-11-20T14:47")
        self.assertEqual(self.last_checked(), "2026-11-20T06:17+11:00")
        self.assertEqual((self.folder / "data" / "council.json").read_text(encoding="utf-8"), saved)

    def test_a_failed_day_counts_once_and_the_next_run_can_make_up_for_it(self):
        self.world.council_html = fetch.FetchError("the server answered 503")
        for moment in ("06:17", "11:47", "14:47"):
            self.run_at(f"2026-11-20T{moment}")
        self.assertEqual(len(self.asked()), 3)
        self.assertEqual(self.world.state().council_failures, 1)
        self.world.council_html = answer()
        self.run_at("2026-11-20T15:40")
        self.assertEqual(self.world.state().council_failures, 0)
        self.assertEqual(self.last_checked(), "2026-11-20T06:17+11:00")

    def test_two_days_of_refusals_are_pointed_out(self):
        self.world.council_html = REFUSED
        self.run_at("2026-11-20T06:17")
        self.assertEqual(self.world.alerts, [])
        self.run_at("2026-11-21T06:17")
        self.assertEqual([alert.title for alert in self.world.alerts], ["The council page cannot be read"])
        self.assertIn("asked from Sydney, the council's website answered 403", self.world.alerts[0].body)

    def test_nothing_asks_the_program_while_the_times_are_copied_by_hand(self):
        self.configure('read = "by hand"\n' + SETTINGS)
        self.run_at("2026-11-20T06:17", by_hand=str(self.folder / "no-copies.toml"))
        self.assertEqual(self.asked(), [])

    def test_a_run_can_leave_the_program_alone(self):
        self.run_at("2026-11-20T06:17", skip_council=True)
        self.run_at("2026-11-20T06:18", offline=True)
        self.assertEqual(self.asked(), [])


class WatchdogTest(unittest.TestCase):
    def test_the_issue_says_where_to_look(self):
        state, today = State(council_failures=2, council_error="the server answered 540"), date(2026, 11, 20)

        def body(**settings) -> str:
            (found,) = watchdog.alerts(state, october_store(today), today, load_config(**settings))
            return found.body

        self.assertIn("press **Resume project**", body(sydney_url=URL, sydney_key=KEY))
        self.assertNotIn("Sydney", body())


if __name__ == "__main__":
    unittest.main()
