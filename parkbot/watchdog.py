"""Tell the owner when something needs attention.

The channel should never go quiet or wrong without anybody knowing. When a
source keeps failing, this opens an issue in the GitHub repository (GitHub
emails the owner about new issues) and closes it again once the problem has
gone. It uses the ``gh`` command, which is present on GitHub's runners.
Outside GitHub Actions it does nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import date

from .config import Config
from .status import long_date, short_date
from .store import CouncilStore, State

PREFIX = "[watchdog] "

# Runs in a row a source must fail before an issue is opened. With about seven
# runs a day this is a little over half a day, so one bad hour raises no alarm.
FAILED_RUNS = 4
# The council's page is asked only once a day, so each failure there is a whole
# day. Two days in a row is enough to point it out.
COUNCIL_FAILED_DAYS = 2
# Days the council's page may lag behind before an issue points it out.
LAG_DAYS = 7
# While the times are copied by hand: when the copied times end in fewer days
# than this, an issue asks for the next month to be copied.
COPY_AHEAD_DAYS = 3


@dataclass(frozen=True)
class Alert:
    title: str
    body: str


def _quoted(problem: str) -> str:
    """A failure's description, set as plain text inside an issue.

    Part of it may be another service's own words. Inside a code span they are
    only shown: they cannot become a link, a picture or a mention of somebody.
    """
    words = " ".join((problem or "unknown").replace("`", "'").split())
    return f"`{words[:500]}`"


def alerts(state: State, store: CouncilStore, today: date, config: Config) -> list[Alert]:
    """Everything that currently deserves the owner's attention."""
    found: list[Alert] = []

    if config.council_by_hand:
        latest = store.latest_day
        if latest is None or (latest - today).days < COPY_AHEAD_DAYS:
            ends = (
                f"The booking times copied from the council's page go up to {short_date(latest)}."
                if latest
                else "No booking times have been copied from the council's page yet."
            )
            found.append(
                Alert(
                    "Copy the council's next month",
                    f"{ends} After that the page and the alerts use the usual weekly pattern, and mark it \"usual\".\n\n"
                    "What to do: open the council's page, take a screenshot of its table, and add its times to "
                    "`council-by-hand.toml` as a new `[[copy]]` (the file says how).\n\n"
                    f"Page: {config.council_url}\n\n"
                    f"This issue closes by itself once the copied times reach at least {COPY_AHEAD_DAYS} days ahead.",
                )
            )
    elif state.council_failures >= COUNCIL_FAILED_DAYS:
        causes = (
            "the council's site may be blocking the checker, or the table's "
            "layout has changed and the reader in `parkbot/council.py` needs a small update."
        )
        if config.sydney_url:
            causes = (
                "it is one of these:\n\n"
                "- The program in Sydney has stopped. Open https://supabase.com/dashboard and look at the `citizens-bark` "
                "project. If it is paused, press **Resume project**.\n"
                "- The council's site turns that program away too (the problem above then says it answered 403). "
                "The times can be copied by hand instead: see the README.\n"
                "- The table's layout has changed, and the reader in `parkbot/council.py` needs a small update."
            )
        found.append(
            Alert(
                "The council page cannot be read",
                f"The council's page could not be read on the last {state.council_failures} days it was asked.\n\n"
                f"- Problem: {_quoted(state.council_error)}\n"
                f"- Page: {config.council_url}\n"
                f"- Last good read: {long_date(store.last_read) if store.last_read else 'never'}\n\n"
                "The alerts keep going with the last good copy and the usual pattern, and they say so.\n\n"
                "What to do: open the page in a browser. If it loads and still shows a table with the "
                f"weekdays across the top, {causes}\n\n"
                "This issue closes by itself when the page can be read again.",
            )
        )
    elif state.uncovered_since and (today - state.uncovered_since).days >= LAG_DAYS:
        latest = store.latest_day
        found.append(
            Alert(
                "The council page is out of date",
                f"The council's page has not covered today's date since {long_date(state.uncovered_since)}. "
                + (f"Its table only goes up to {long_date(latest)}.\n\n" if latest else "\n\n")
                + "The alerts are using the usual weekly pattern and are marked \"not confirmed\".\n\n"
                "What to do: nothing is broken. If the usual pattern has changed, edit `schedule.toml`. "
                "It may also help to ask the council to update the page.\n\n"
                f"Page: {config.council_url}\n\n"
                "This issue closes by itself when the council's page covers today again.",
            )
        )

    if state.weather_failures >= FAILED_RUNS:
        found.append(
            Alert(
                "The rain forecast cannot be read",
                f"The last {state.weather_failures} checks could not get the forecast from Open-Meteo.\n\n"
                f"- Problem: {_quoted(state.weather_error)}\n\n"
                "The alerts keep going. They use the last forecast that loaded for up to 12 hours, "
                "and after that they leave out the rain line.\n\n"
                "This issue closes by itself when the forecast is back.",
            )
        )

    if state.telegram_error:
        found.append(
            Alert(
                "The Telegram post is not going out",
                f"The daily post could not be sent to the channel.\n\n- Problem: {_quoted(state.telegram_error)}\n\n"
                "What to check:\n"
                "1. The repository secret `TELEGRAM_BOT_TOKEN` holds the token from @BotFather "
                "(Settings, Secrets and variables, Actions).\n"
                f"2. `telegram.channel` in `config.toml` is the channel's link name (now `{config.channel or 'empty'}`).\n"
                "3. The bot is an administrator of the channel with Post Messages switched on.\n\n"
                "This issue closes by itself after the next post that works.",
            )
        )
    return found


def _gh(arguments: list[str], run=subprocess.run) -> str:
    result = run(["gh", *arguments], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "gh failed").strip()[:300])
    return result.stdout


def _opened_by_the_job(item: dict) -> bool:
    """Whether the daily job opened this issue itself.

    The repository is public, so anyone can open an issue, and could give it a
    watchdog title. Such an issue must not stand in for a real one (the owner
    would not hear of the real problem), and the job must not close it either.
    The job's own issues are opened as GitHub's Actions bot, which ``gh``
    names "app/github-actions" (and GitHub's API "github-actions[bot]").
    """
    author = item.get("author")
    login = str(author.get("login", "")) if isinstance(author, dict) else ""
    return login.removeprefix("app/").removesuffix("[bot]") == "github-actions"


def sync(current: list[Alert], run=subprocess.run, environ: dict[str, str] | None = None) -> list[str]:
    """Open an issue for each new alert and close the ones that no longer apply.

    Returns a line for each thing it did. Never raises: a watchdog that breaks
    the run it is watching would be worse than none.
    """
    environ = os.environ if environ is None else environ
    if not (environ.get("GITHUB_ACTIONS") and environ.get("GH_TOKEN")):
        return []
    done: list[str] = []
    try:
        listed = json.loads(_gh(["issue", "list", "--state", "open", "--limit", "100", "--json", "number,title,author"], run))
        open_issues = {
            item["title"]: item["number"]
            for item in listed
            if str(item.get("title", "")).startswith(PREFIX) and _opened_by_the_job(item)
        }
        wanted = {PREFIX + alert.title: alert for alert in current}
        for title, alert in wanted.items():
            if title not in open_issues:
                _gh(["issue", "create", "--title", title, "--body", alert.body], run)
                done.append(f"opened issue: {title}")
        for title, number in open_issues.items():
            if title not in wanted:
                _gh(["issue", "close", str(number), "--comment", "This has cleared up, so the checker is closing the issue."], run)
                done.append(f"closed issue: {title}")
    except Exception as error:  # noqa: BLE001 - see the docstring
        done.append(f"watchdog could not update the issues: {error}")
    return done
