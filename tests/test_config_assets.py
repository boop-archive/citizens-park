import re
import tempfile
import unittest
from datetime import date
from pathlib import Path

from parkbot import config as config_module
from parkbot.config import ConfigError
from parkbot.pattern import ScheduleError, load_seasons

from .helpers import CONFIG_FILE, ROOT

GOOD = CONFIG_FILE.read_text(encoding="utf-8")


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.path = Path(self._folder.name) / "config.toml"

    def load(self, text: str):
        self.path.write_text(text, encoding="utf-8")
        return config_module.load(self.path)

    def changed(self, old: str, new: str):
        self.assertIn(old, GOOD)
        return self.load(GOOD.replace(old, new))

    def test_reads_the_settings(self):
        config = self.load(GOOD)
        self.assertEqual(config.park_name, "Citizens Park oval")
        self.assertEqual(config.park_short, "Citizens Park")
        self.assertEqual((config.day_start, config.lights_off), (6 * 60, 22 * 60))
        # With no day_end, the page's timeline runs until the lights go off.
        self.assertEqual(config.day_end, 22 * 60)
        self.assertEqual((config.alert_weekdays, config.alert_weekends, config.alert_until), (15 * 60, 8 * 60, 19 * 60))
        # With no advice hours, the post looks for the best window between 5 and 9 PM.
        self.assertEqual((config.advice_from, config.advice_until), (17 * 60, 21 * 60))
        self.assertEqual(config.channel, "ExampleParkDogs")
        self.assertEqual(config.channel_url, "https://t.me/ExampleParkDogs")
        self.assertEqual(config.site_url, "https://example.org/park/")
        self.assertEqual(str(config.zone), "Australia/Melbourne")

    def test_channel_can_be_written_several_ways(self):
        for written in ("ExampleParkDogs", "@ExampleParkDogs", "t.me/ExampleParkDogs", "https://t.me/ExampleParkDogs", "https://t.me/ExampleParkDogs/"):
            with self.subTest(written=written):
                config = self.changed('channel = "ExampleParkDogs"', f'channel = "{written}"')
                self.assertEqual(config.channel, "ExampleParkDogs")

    def test_an_empty_channel_means_no_telegram(self):
        config = self.changed('channel = "ExampleParkDogs"', 'channel = ""')
        self.assertEqual(config.channel, "")
        self.assertEqual(config.channel_url, "")

    def test_a_channel_title_is_not_a_link_name(self):
        for written in ("Citizens Park Dogs", "Собаки_парку", "t.me/s/ExampleParkDogs"):
            with self.subTest(written=written), self.assertRaisesRegex(ConfigError, "link name"):
                self.changed('channel = "ExampleParkDogs"', f'channel = "{written}"')

    def test_an_invite_link_to_a_private_channel_is_explained(self):
        for written in ("https://t.me/+AbCdEf-123_xyz", "t.me/joinchat/AbCdEf123"):
            with self.subTest(written=written), self.assertRaisesRegex(ConfigError, "private channel"):
                self.changed('channel = "ExampleParkDogs"', f'channel = "{written}"')

    def test_a_section_of_the_wrong_kind_is_reported_not_crashed_on(self):
        with self.assertRaisesRegex(ConfigError, r"telegram should be a section that starts with a \[telegram\] line"):
            self.load("telegram = 5\n" + GOOD.replace("[telegram]", "[telegram_old]"))

    def test_the_page_address_gets_its_closing_slash(self):
        config = self.changed('url = "https://example.org/park/"', 'url = "https://example.org/park"')
        self.assertEqual(config.site_url, "https://example.org/park/")

    def test_addresses_must_be_https(self):
        with self.assertRaisesRegex(ConfigError, "site.url must be an https:// address"):
            self.changed('url = "https://example.org/park/"', 'url = "http://example.org/park/"')
        with self.assertRaisesRegex(ConfigError, "site.tip_url must be an https:// address"):
            self.changed('tip_url = ""', 'tip_url = "ko-fi.com/example"')
        with self.assertRaisesRegex(ConfigError, "site.url is empty"):
            self.changed('url = "https://example.org/park/"', 'url = ""')

    def test_an_address_cannot_carry_markup(self):
        with self.assertRaises(ConfigError):
            self.changed('tip_url = ""', "tip_url = 'https://ko-fi.com/x\"><script>'")

    def test_the_page_name_is_optional(self):
        self.assertEqual(self.load(GOOD).display_name, "Citizens Park")
        named = self.changed('name = ""', 'name = " Citizens Bark "')
        self.assertEqual(named.site_name, "Citizens Bark")
        self.assertEqual(named.display_name, "Citizens Bark")
        without = self.load(GOOD.replace('name = ""\n', ""))
        self.assertEqual(without.site_name, "")

    def test_the_timeline_can_end_before_the_lights_go_off(self):
        config = self.changed('day_start = "06:00"', 'day_start = "07:00"\nday_end = "21:00"')
        self.assertEqual((config.day_start, config.day_end, config.lights_off), (7 * 60, 21 * 60, 22 * 60))

    def test_the_about_block_is_optional(self):
        plain = self.load(GOOD)
        self.assertEqual((plain.about_text, plain.about_link, plain.about_link_text), ("", "", ""))

        about = '\n[about]\ntext = " Hi, I am Sofia. "\nlink = "https://www.instagram.com/example"\nlink_text = " @example on Instagram "\n'
        config = self.load(GOOD + about)
        self.assertEqual(config.about_heading, "About me")
        self.assertEqual(config.about_text, "Hi, I am Sofia.")
        self.assertEqual(config.about_link, "https://www.instagram.com/example")
        self.assertEqual(config.about_link_text, "@example on Instagram")

        # A link with no words of its own shows its address. A heading can be chosen.
        config = self.load(GOOD + '\n[about]\nheading = "Who runs this"\ntext = "Hello."\nlink = "https://www.instagram.com/example/"\n')
        self.assertEqual(config.about_heading, "Who runs this")
        self.assertEqual(config.about_link_text, "www.instagram.com/example")

    def test_the_about_link_must_be_a_plain_https_address(self):
        for written in ("instagram.com/example", "http://www.instagram.com/example", "javascript:alert(1)", 'https://x.example/"><script>'):
            with self.subTest(written=written), self.assertRaisesRegex(ConfigError, "about.link must be an https:// address"):
                self.load(GOOD + f"\n[about]\ntext = \"Hello.\"\nlink = '{written}'\n")
        with self.assertRaisesRegex(ConfigError, r"about should be a section that starts with a \[about\] line"):
            self.load('about = "Hello."\n' + GOOD)

    def test_the_soft_warning_is_optional_and_can_have_a_last_day(self):
        plain = self.load(GOOD)
        self.assertEqual((plain.notice_heading, plain.notice_text, plain.notice_until), ("", "", None))

        config = self.load(GOOD + '\n[notice]\nheading = " Gastro "\ntext = " It may be about. "\nuntil = "2026-11-30"\n')
        self.assertEqual((config.notice_heading, config.notice_text), ("Gastro", "It may be about."))
        self.assertEqual(config.notice_until, date(2026, 11, 30))
        # The day can also be written without quotation marks. An empty one means no last day.
        self.assertEqual(self.load(GOOD + "\n[notice]\nuntil = 2026-11-30\n").notice_until, date(2026, 11, 30))
        self.assertIsNone(self.load(GOOD + '\n[notice]\ntext = "Hello."\nuntil = ""\n').notice_until)
        for written in ("30 November", "2026-11-31", "30/11/2026"):
            with self.subTest(written=written), self.assertRaisesRegex(ConfigError, "notice.until should be a day, such as 2027-01-15"):
                self.load(GOOD + f'\n[notice]\ntext = "Hello."\nuntil = "{written}"\n')
        with self.assertRaisesRegex(ConfigError, r"notice should be a section that starts with a \[notice\] line"):
            self.load('notice = "Hello."\n' + GOOD)

    def test_the_feedback_address_is_optional_and_must_be_an_email_address(self):
        self.assertEqual(self.load(GOOD).feedback_email, "")
        config = self.changed('repo_url = "https://example.org/code"', 'repo_url = "https://example.org/code"\nfeedback_email = " hello+park@mail.example.org "')
        self.assertEqual(config.feedback_email, "hello+park@mail.example.org")
        # It becomes part of a link on the page, so nothing but a plain address is taken.
        for written in ("hello", "hello@example", "mailto:hello@example.org", "hello@example.org?cc=x@example.org", 'hello@example.org"><script>', "a b@example.org", "hello@exam ple.org"):
            with self.subTest(written=written), self.assertRaisesRegex(ConfigError, "site.feedback_email should be an email address"):
                self.changed('repo_url = "https://example.org/code"', f"repo_url = \"https://example.org/code\"\nfeedback_email = '{written}'")

    def test_the_alert_has_one_time_for_weekdays_and_one_for_weekends(self):
        config = self.load(GOOD)
        friday, saturday, sunday, monday = (date(2026, 11, day) for day in (20, 21, 22, 23))
        self.assertEqual([config.alert_at(day) for day in (friday, saturday, sunday, monday)], [15 * 60, 8 * 60, 8 * 60, 15 * 60])
        # The alert may go out from half an hour before its time: the check that sends it runs a little early.
        self.assertEqual(config_module.ALERT_LEAD, 30)
        self.assertEqual([config.alert_from(day) for day in (friday, saturday)], [14 * 60 + 30, 7 * 60 + 30])

    def test_without_an_alerts_section_the_alert_keeps_its_usual_times(self):
        start = GOOD.index("[alerts]")
        config = self.load(GOOD[:start] + GOOD[GOOD.index("[site]") :])
        self.assertEqual((config.alert_weekdays, config.alert_weekends, config.alert_until), (16 * 60, 8 * 60, 19 * 60))
        with self.assertRaisesRegex(ConfigError, r"alerts should be a section that starts with a \[alerts\] line"):
            self.load('alerts = "16:00"\n' + GOOD.replace("[alerts]", "[alerts_old]"))

    def test_the_old_names_for_the_alert_time_are_refused_not_ignored(self):
        for old in ("post_from", "post_until"):
            with self.subTest(old=old), self.assertRaisesRegex(ConfigError, rf"telegram\.{old} is no longer used.*\[alerts\]"):
                self.changed('channel = "ExampleParkDogs"', f'channel = "ExampleParkDogs"\n{old} = "14:30"')

    def test_the_hours_for_the_best_window_can_be_set(self):
        config = self.changed('channel = "ExampleParkDogs"', 'channel = "ExampleParkDogs"\nadvice_from = "16:30"\nadvice_until = "20:00"')
        self.assertEqual((config.advice_from, config.advice_until), (16 * 60 + 30, 20 * 60))

    def test_times_must_make_sense(self):
        with self.assertRaisesRegex(ConfigError, "alerts.weekdays must be earlier than alerts.until"):
            self.changed('weekdays = "15:00"', 'weekdays = "19:00"')
        with self.assertRaisesRegex(ConfigError, "alerts.weekends must be earlier than alerts.until"):
            self.changed('weekends = "08:00"', 'weekends = "19:30"')
        # The alert may go out half an hour early, and that must still be the same day.
        with self.assertRaisesRegex(ConfigError, "alerts.weekends must be 30 minutes after midnight or later"):
            self.changed('weekends = "08:00"', 'weekends = "00:29"')
        self.assertEqual(self.changed('weekends = "08:00"', 'weekends = "00:30"').alert_weekends, 30)
        with self.assertRaisesRegex(ConfigError, "advice_from must be earlier than telegram.advice_until"):
            self.changed('channel = "ExampleParkDogs"', 'channel = "ExampleParkDogs"\nadvice_from = "21:00"\nadvice_until = "17:00"')
        with self.assertRaisesRegex(ConfigError, "day_start must be earlier than park.lights_off"):
            self.changed('day_start = "06:00"', 'day_start = "23:00"')
        with self.assertRaisesRegex(ConfigError, "day_start must be earlier than park.day_end"):
            self.changed('day_start = "06:00"', 'day_start = "09:00"\nday_end = "08:00"')
        with self.assertRaises(ConfigError):
            self.changed('weekdays = "15:00"', 'weekdays = "three o\'clock"')

    def test_an_unknown_time_zone(self):
        with self.assertRaisesRegex(ConfigError, "not a known time zone"):
            self.changed('timezone = "Australia/Melbourne"', 'timezone = "Australia/Richmond"')

    def test_a_missing_setting_is_named(self):
        with self.assertRaisesRegex(ConfigError, "latitude"):
            self.changed("latitude = -37.8146\n", "")
        with self.assertRaisesRegex(ConfigError, "council"):
            self.load(GOOD.split("[council]")[0])

    def test_a_typing_slip_is_reported_not_crashed_on(self):
        with self.assertRaisesRegex(ConfigError, "not valid TOML"):
            self.load(GOOD.replace('suburb = "Richmond"', 'suburb = "Richmond'))
        with self.assertRaisesRegex(ConfigError, "not found"):
            config_module.load(Path(self._folder.name) / "nowhere.toml")


class ScheduleFileTest(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.path = Path(self._folder.name) / "schedule.toml"

    def load(self, text: str):
        self.path.write_text(text, encoding="utf-8")
        return load_seasons(self.path)

    def test_reads_a_season(self):
        seasons = self.load('[[season]]\nname = "summer"\nmonths = [12, 1, 2]\n[season.week]\nmon = ["16:00-17:00", "18:00-19:00"]\n')
        self.assertEqual(len(seasons), 1)
        self.assertEqual(seasons[0].months, frozenset({12, 1, 2}))
        self.assertEqual([slot.to_text() for slot in seasons[0].week[0]], ["16:00-17:00", "18:00-19:00"])
        self.assertEqual(seasons[0].week[1], ())
        self.assertFalse(seasons[0].rough)

    def test_a_missing_file_means_no_usual_pattern(self):
        self.assertEqual(load_seasons(Path(self._folder.name) / "nowhere.toml"), [])

    def test_mistakes_are_explained(self):
        with self.assertRaisesRegex(ScheduleError, "unknown weekday 'monday'"):
            self.load('[[season]]\nmonths = [1]\n[season.week]\nmonday = ["16:00-17:00"]\n')
        with self.assertRaisesRegex(ScheduleError, "months must be numbers from 1 to 12"):
            self.load("[[season]]\nmonths = [13]\n")
        with self.assertRaisesRegex(ScheduleError, "not valid TOML"):
            self.load("[[season]\nmonths = [1]\n")
        with self.assertRaises(ScheduleError):
            self.load('[[season]]\nmonths = [1]\n[season.week]\nmon = ["4pm till late"]\n')


class RealFilesTest(unittest.TestCase):
    """The files this repository actually runs with. These tests fail when an edit breaks one."""

    def test_config_toml_loads(self):
        config = config_module.load(ROOT / "config.toml")
        self.assertTrue(config.site_url.startswith("https://"))
        self.assertTrue(config.council_url.startswith("https://"))
        # Taras asked for the alert at 4 PM on weekdays and at 8 AM on weekends.
        self.assertEqual((config.alert_weekdays, config.alert_weekends), (16 * 60, 8 * 60))
        self.assertLess(config.alert_weekdays, config.alert_until)
        self.assertLess(config.day_start, config.day_end)
        # Taras asked for the best window to be looked for between 5 and 9 PM.
        self.assertEqual((config.advice_from, config.advice_until), (17 * 60, 21 * 60))

    def test_the_job_checks_morning_afternoon_and_evening(self):
        # At least one planned check before noon and one after it, so the page is never
        # left with only yesterday's reading for long.
        workflow = (ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        hours = [int(hour) for _minute, hour in re.findall(r'cron: "(\d+) (\d+) \* \* \*"\n\s+timezone: "Australia/Melbourne"', workflow)]
        self.assertTrue(any(hour < 12 for hour in hours), "no check is planned for the morning")
        self.assertTrue(any(12 <= hour < 17 for hour in hours), "no check is planned for the afternoon")
        self.assertTrue(any(hour >= 17 for hour in hours), "no check is planned for the evening")

    def test_schedule_toml_loads_and_no_month_is_claimed_twice(self):
        seasons = load_seasons(ROOT / "schedule.toml")
        self.assertTrue(seasons, "schedule.toml should describe at least one season")
        months = [month for season in seasons for month in season.months]
        self.assertEqual(len(months), len(set(months)), "a month appears in two seasons")

    def test_the_qr_code_points_at_the_page(self):
        config = config_module.load(ROOT / "config.toml")
        held = (ROOT / "assets" / "qr-url.txt").read_text(encoding="utf-8").strip()
        # "?qr" lets the stats page tell a visit through the code from others.
        self.assertEqual(
            held,
            config.site_url + "?qr",
            "The QR code still points at the old address. Make it again: see 'If the page's address changes' in the README.",
        )

    def test_the_icons_and_qr_code_are_in_place(self):
        for name in ("qr.svg", "qr.png", "favicon.svg", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"):
            with self.subTest(name=name):
                self.assertGreater((ROOT / "assets" / name).stat().st_size, 100)
        self.assertIn("<svg", (ROOT / "assets" / "qr.svg").read_text(encoding="utf-8"))
        self.assertEqual((ROOT / "assets" / "qr.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_the_scheduled_job_posts_inside_the_posting_window(self):
        # The post goes out on the first run inside the day's window, so the first
        # runs planned inside it are the post run and its two backups. They must sit
        # close to the alert's time: an hour after it at the latest.
        config = config_module.load(ROOT / "config.toml")
        workflow = (ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        local_runs = re.findall(r'cron: "(\d+) (\d+) \* \* \*"\n\s+timezone: "Australia/Melbourne"', workflow)
        self.assertGreaterEqual(len(local_runs), 3)
        runs = [int(hour) * 60 + int(minute) for minute, hour in local_runs]
        for name, day in (("weekdays", date(2026, 11, 20)), ("weekends", date(2026, 11, 21))):
            with self.subTest(name):
                opens, at = config.alert_from(day), config.alert_at(day)
                near = [run for run in runs if opens <= run <= at + 60]
                self.assertGreaterEqual(len(near), 3, f"config.toml's alert time on {name} and the run times in daily.yml no longer line up")

    def test_the_safety_nets_in_plain_utc_fall_inside_each_days_window(self):
        # A cron line without a time zone is in UTC, so it runs an hour earlier by the
        # clock in winter. Whatever the season, one of them must land inside the
        # window of a weekday and one inside the window of a weekend day.
        config = config_module.load(ROOT / "config.toml")
        workflow = (ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        plain = re.findall(r'- cron: "(\d+) (\d+) \* \* \*"\n(?!\s+timezone:)', workflow)
        self.assertGreaterEqual(len(plain), 1)
        for name, day in (("weekdays", date(2026, 11, 20)), ("weekends", date(2026, 11, 21))):
            for season, ahead_of_utc in (("summer", 11), ("winter", 10)):
                with self.subTest(name, season=season):
                    local = [((int(hour) + ahead_of_utc) * 60 + int(minute)) % 1440 for minute, hour in plain]
                    inside = [run for run in local if config.alert_from(day) <= run <= config.alert_at(day) + 60]
                    self.assertTrue(inside, f"no plain-UTC run lands near the alert's time on {name} in {season}")

    def test_the_scheduled_job_cannot_post_twice(self):
        # Two things together keep a day to one post. Runs take turns, and each run
        # starts from the newest copy of the branch, so it sees what the run before it
        # saved in data/. Without the second, a run that had to wait its turn would
        # work from the copy made when it was asked for, and post again.
        workflow = (ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        self.assertRegex(workflow, r"\nconcurrency:\n  group: daily-check\n  cancel-in-progress: false\n")
        self.assertRegex(workflow, r"uses: actions/checkout@v\d+\n\s+with:\n\s+ref: \$\{\{ github\.ref \}\}\n")

    def test_each_job_has_only_the_rights_it_needs(self):
        workflow = (ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        # Nothing for the workflow as a whole, so a job that asks for nothing gets nothing.
        self.assertRegex(workflow, r"\npermissions: \{\}\n")
        check, publish = workflow.split("\n  publish:\n")
        check = check.split("\njobs:\n")[1]

        def rights(job: str) -> list[tuple[str, str]]:
            """The lines straight after the job's "permissions:" line."""
            found = []
            for line in job.split("    permissions:\n")[1].splitlines():
                match = re.fullmatch(r"      ([a-z-]+): (write|read)(?: +#.*)?", line)
                if not match:
                    break
                found.append((match.group(1), match.group(2)))
            return sorted(found)

        self.assertEqual(rights(check), [("contents", "write"), ("issues", "write")])
        # The job that publishes the page cannot change the repository.
        self.assertEqual(rights(publish), [("id-token", "write"), ("pages", "write")])
        # The bot token is handed to one step only: the one that runs the check.
        self.assertEqual(workflow.count("secrets.TELEGRAM_BOT_TOKEN"), 1)
        self.assertNotIn("secrets.", publish)
        tests = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertRegex(tests, r"\npermissions:\n  contents: read\n")
        self.assertNotIn("secrets.", tests)
        # Neither workflow runs on a pull request with the repository's secrets and write access.
        for text in (workflow, tests):
            self.assertNotIn("pull_request_target", text)


if __name__ == "__main__":
    unittest.main()
