"""Times copied by hand from the council's page (council-by-hand.toml), while its website turns the checker away."""

import argparse
import dataclasses
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from parkbot import byhand, cli, site, watchdog
from parkbot.config import ConfigError, load
from parkbot.council import DayEntry
from parkbot.status import plan_day
from parkbot.store import CouncilStore, State
from parkbot.timeparse import Slot

from .helpers import CONFIG_FILE, ROOT, SCHEDULE_FILE, load_config, october_store, seasons
from .test_cli import FakeWorld

MELBOURNE = ZoneInfo("Australia/Melbourne")

ONE_COPY = """
[[copy]]
checked = 2026-12-22T16:46:00+11:00

[copy.days]
2026-12-21 = []
2026-12-22 = ["16:15-19:30"]
2026-12-23 = ["10:00-12:00", "16:00-18:00"]
2026-12-24 = "Maintenance"
"""


class FileTest(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.path = Path(self._folder.name) / byhand.FILE

    def copies(self, text: str) -> list[byhand.Copy]:
        self.path.write_text(text, encoding="utf-8")
        return byhand.load(self.path, MELBOURNE)

    def refused(self, text: str) -> str:
        with self.assertRaises(byhand.ByHandError) as caught:
            self.copies(text)
        return str(caught.exception)

    def test_the_repositorys_own_file_reads(self):
        # The daily check reads this file at every run, so a slip in it is caught here first.
        copies = byhand.load(ROOT / byhand.FILE, MELBOURNE)
        self.assertTrue(copies)
        for copy in copies:
            self.assertIsNotNone(copy.checked.tzinfo)
            self.assertTrue(copy.days)

    def test_each_kind_of_cell(self):
        (copy,) = self.copies(ONE_COPY)
        self.assertEqual(copy.checked, datetime(2026, 12, 22, 16, 46, tzinfo=MELBOURNE))
        self.assertEqual(copy.days[date(2026, 12, 21)], DayEntry())
        self.assertEqual(copy.days[date(2026, 12, 22)], DayEntry((Slot(16 * 60 + 15, 19 * 60 + 30),)))
        self.assertEqual(copy.days[date(2026, 12, 23)], DayEntry((Slot(600, 720), Slot(960, 1080))))
        self.assertEqual(copy.days[date(2026, 12, 24)], DayEntry((), "Maintenance"))

    def test_a_time_without_its_zone_is_taken_as_the_parks(self):
        (copy,) = self.copies(ONE_COPY.replace("2026-12-22T16:46:00+11:00", "2026-12-22T16:46:00"))
        self.assertEqual(copy.checked, datetime(2026, 12, 22, 16, 46, tzinfo=MELBOURNE))

    def test_the_copies_come_oldest_first(self):
        older = ONE_COPY.replace("2026-12-22T16:46:00+11:00", "2026-11-30T09:00:00+11:00")
        copies = self.copies(ONE_COPY + older)
        self.assertEqual([copy.checked.day for copy in copies], [30, 22])

    def test_no_file_is_no_copies(self):
        self.assertEqual(byhand.load(self.path, MELBOURNE), [])

    def test_mistakes_are_named(self):
        self.assertIn("16:15-7:30pm", self.refused(ONE_COPY.replace('"16:15-19:30"', '"16:15-7:30pm"')))
        self.assertIn("not a date", self.refused(ONE_COPY.replace("2026-12-21 = []", "Monday = []")))
        self.assertIn("checked", self.refused(ONE_COPY.replace("checked = 2026-12-22T16:46:00+11:00", "")))
        self.assertIn("no bookings", self.refused(ONE_COPY.replace('"Maintenance"', '""')))
        self.assertIn("no days", self.refused("[[copy]]\nchecked = 2026-12-22T16:46:00+11:00\n"))
        self.assertIn("not valid TOML", self.refused("[[copy]\n"))


class TakeInTest(unittest.TestCase):
    def setUp(self):
        self.copy = byhand.Copy(
            datetime(2026, 12, 22, 16, 46, tzinfo=MELBOURNE),
            {date(2026, 12, 22): DayEntry(), date(2026, 12, 23): DayEntry((Slot(960, 1020),))},
        )

    def test_a_copy_is_a_read_of_the_councils_page(self):
        store = CouncilStore(
            days={date(2026, 12, 22): DayEntry((Slot(975, 1230),)), date(2026, 12, 11): DayEntry((Slot(960, 1200),))},
            last_read=date(2026, 12, 11),
            last_read_at=datetime(2026, 12, 11, 9, 0, tzinfo=MELBOURNE),
        )
        self.assertIs(byhand.take_in([self.copy], store, MELBOURNE), self.copy)
        self.assertEqual(store.days[date(2026, 12, 22)], DayEntry())
        self.assertEqual(store.days[date(2026, 12, 23)], DayEntry((Slot(960, 1020),)))
        self.assertEqual(store.days[date(2026, 12, 11)], DayEntry((Slot(960, 1200),)), "a day outside the copy stays")
        self.assertEqual(store.last_read, date(2026, 12, 22))
        self.assertEqual(store.last_read_at, datetime(2026, 12, 22, 16, 46, tzinfo=MELBOURNE))

    def test_a_copy_older_than_the_last_read_is_passed_over(self):
        later = datetime(2026, 12, 23, 9, 0, tzinfo=MELBOURNE)
        store = CouncilStore(days={date(2026, 12, 22): DayEntry((Slot(975, 1230),))}, last_read=later.date(), last_read_at=later)
        self.assertIsNone(byhand.take_in([self.copy], store, MELBOURNE))
        self.assertEqual(store.days[date(2026, 12, 22)], DayEntry((Slot(975, 1230),)))
        self.assertEqual(store.last_read_at, later)

    def test_taking_the_same_copy_in_again_changes_nothing(self):
        store = CouncilStore()
        byhand.take_in([self.copy], store, MELBOURNE)
        before = dataclasses.replace(store, days=dict(store.days))
        byhand.take_in([self.copy], store, MELBOURNE)
        self.assertEqual(store, before)


class ConfigTest(unittest.TestCase):
    def config_with(self, line: str):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            text = CONFIG_FILE.read_text(encoding="utf-8")
            path.write_text(text.replace("[council]\n", f"[council]\n{line}\n", 1), encoding="utf-8")
            return load(path)

    def test_how_the_times_are_read(self):
        self.assertFalse(load(CONFIG_FILE).council_by_hand, "automatic unless the file says otherwise")
        self.assertTrue(self.config_with('read = "by hand"').council_by_hand)
        self.assertTrue(self.config_with('read = "By-hand"').council_by_hand)
        self.assertFalse(self.config_with('read = "automatic"').council_by_hand)
        with self.assertRaises(ConfigError):
            self.config_with('read = "sometimes"')


class FreshnessTest(unittest.TestCase):
    def test_a_copy_is_fresh_for_about_a_month(self):
        day = date(2026, 10, 30)  # in the October table
        store = october_store(date(2026, 10, 1))
        store.last_read = day - timedelta(days=20)
        self.assertTrue(plan_day(day, store, seasons(), day).stale, "a read 20 days old is old for the automatic check")
        self.assertFalse(plan_day(day, store, seasons(), day, by_hand=True).stale)
        store.last_read = day - timedelta(days=40)
        self.assertTrue(plan_day(day, store, seasons(), day, by_hand=True).stale)


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        self.config = load_config(council_by_hand=True)
        # The October fixture's table goes up to Sat 31 October.
        self.store = october_store(date(2026, 10, 1))

    def titles(self, state: State, today: date) -> list[str]:
        return [alert.title for alert in watchdog.alerts(state, self.store, today, self.config)]

    def test_a_reminder_before_the_copied_times_run_out(self):
        self.assertEqual(self.titles(State(), date(2026, 10, 28)), [])
        found = watchdog.alerts(State(), self.store, date(2026, 10, 29), self.config)
        self.assertEqual([alert.title for alert in found], ["Copy the council's next month"])
        self.assertIn("go up to Sat 31 Oct", found[0].body)
        self.assertIn("council-by-hand.toml", found[0].body)
        self.assertIn("https://council.example/parks/citizens-park", found[0].body)

    def test_nothing_about_a_page_that_is_not_asked(self):
        state = State(council_failures=9, council_error="the server answered 403", uncovered_since=date(2026, 10, 1))
        self.assertEqual(self.titles(state, date(2026, 10, 20)), [])


class RunTest(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        folder = Path(self._folder.name)
        self.world = FakeWorld(folder)
        self.config_path = folder / "config.toml"
        text = CONFIG_FILE.read_text(encoding="utf-8")
        self.config_path.write_text(text.replace("[council]\n", '[council]\nread = "by hand"\n', 1), encoding="utf-8")
        self.copies = folder / byhand.FILE
        self.copies.write_text(ONE_COPY, encoding="utf-8")
        State(council_failures=11, council_error="the page could not be fetched: the server answered 403").save(folder / "data" / "state.json")

    def run_at(self, now: str) -> int:
        return self.world.run(now, config=str(self.config_path), by_hand=str(self.copies))

    def test_the_council_is_not_asked_and_the_copy_is_used(self):
        self.assertEqual(self.run_at("2026-12-22T18:10"), 0)
        self.assertFalse([url for url, _ in self.world.fetches if "council" in url], "the council's page is never asked")
        self.assertIn("Council page: not asked (times copied by hand", self.world.said())
        self.assertIn("last checked Tue 22 Dec, 4:46 PM, covering up to 24 December", self.world.said())
        state = self.world.state()
        self.assertEqual((state.council_failures, state.council_error), (0, ""))
        self.assertIsNone(state.council_asked)
        saved = json.loads((Path(self._folder.name) / "data" / "council.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["last_read_at"], "2026-12-22T16:46+11:00")
        self.assertEqual(saved["days"]["2026-12-22"], {"slots": ["16:15-19:30"]})
        data = json.loads((Path(self._folder.name) / "site" / "data.json").read_text(encoding="utf-8"))
        self.assertTrue(data["council"]["byHand"])
        self.assertEqual(data["days"][0]["slots"], [[975, 1170]])
        self.assertEqual(data["days"][0]["basis"], "council")

    def test_a_broken_copy_keeps_what_was_saved_and_says_so(self):
        self.assertEqual(self.run_at("2026-12-22T18:10"), 0)
        self.copies.write_text(ONE_COPY.replace('"16:15-19:30"', '"4:15pm"'), encoding="utf-8")
        self.assertEqual(self.run_at("2026-12-23T08:10"), 0)
        self.assertIn("WARNING: Copied times:", self.world.said())
        data = json.loads((Path(self._folder.name) / "site" / "data.json").read_text(encoding="utf-8"))
        self.assertEqual(data["days"][0]["slots"], [[600, 720], [960, 1080]], "Wednesday as the earlier copy had it")


class PageTest(unittest.TestCase):
    def test_how_this_works_says_the_times_are_copied_by_hand(self):
        with tempfile.TemporaryDirectory() as folder:
            day = date(2026, 11, 20)
            store = october_store(day)
            config = load_config(council_by_hand=True)
            plans = [plan_day(day + timedelta(days=offset), store, seasons(), day, by_hand=True) for offset in range(8)]
            now = datetime(2026, 11, 20, 14, 45, tzinfo=MELBOURNE)
            site.build(config, plans, None, store, now, Path(folder) / "site", ROOT / "assets")
            page = (Path(folder) / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn("The times are copied from the council's page by hand, about once a month", page)
        self.assertNotIn("several times a day", page)


if __name__ == "__main__":
    unittest.main()
