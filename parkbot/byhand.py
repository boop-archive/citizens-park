"""Booking times copied by hand from the council's page.

Since Fri 11 Dec 2026 the council's website turns away requests from outside
Australia, and GitHub's computers, where the daily check runs, are overseas.
While ``config.toml`` says ``read = "by hand"``, the daily check does not ask
the council's page at all. Instead someone looks at it, about once a month,
and the times in its table go into ``council-by-hand.toml``. Each look is one
``[[copy]]`` there.

The daily check takes in every copy that is not older than the last read it
already has, oldest first, exactly as if it had read the council's page itself
at that moment. So a newer copy replaces the days it shows, and "Schedule checked"
on the page is when somebody last looked.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from pathlib import Path

from .council import CouncilPage, DayEntry
from .store import CouncilStore
from .timeparse import Slot, merge

FILE = "council-by-hand.toml"


class ByHandError(Exception):
    """``council-by-hand.toml`` holds something that cannot be right."""


@dataclass(frozen=True)
class Copy:
    """One look at the council's table."""

    checked: datetime  # when the council's page was looked at, with its time zone
    days: dict[date, DayEntry]


def _when(value: object, zone: tzinfo, where: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            value = None
    if not isinstance(value, datetime):
        raise ByHandError(f"{where}: checked should be a date and time, such as 2026-12-22T16:46:00+11:00")
    return value.replace(tzinfo=zone) if value.tzinfo is None else value


def _entry(value: object, where: str) -> DayEntry:
    """``["16:15-19:30"]`` is booked times, ``[]`` is "No Bookings", and ``"Maintenance"`` is a word in the cell."""
    if isinstance(value, str):
        if not value.strip():
            raise ByHandError(f"{where}: write [] for a day with no bookings, not an empty word")
        return DayEntry((), value.strip())
    if not isinstance(value, list):
        raise ByHandError(f'{where}: expected a list of times, such as ["16:15-19:30"], or [] for no bookings')
    try:
        return DayEntry(merge([Slot.from_text(str(text)) for text in value]))
    except ValueError as error:
        raise ByHandError(f"{where}: {error}") from error


def load(path: str | Path, zone: tzinfo) -> list[Copy]:
    """Every copy in the file, the oldest first. No file means no copies."""
    try:
        with open(path, "rb") as handle:
            raw = tomllib.load(handle)
    except FileNotFoundError:
        return []
    except tomllib.TOMLDecodeError as error:
        raise ByHandError(f"{path} is not valid TOML: {error}") from error

    listed = raw.get("copy", [])
    if not isinstance(listed, list):
        raise ByHandError(f"{path}: each copy should start with a [[copy]] line")
    copies: list[Copy] = []
    for number, item in enumerate(listed, start=1):
        where = f"{path}, copy {number}"
        if not isinstance(item, dict):
            raise ByHandError(f"{where} should start with a [[copy]] line")
        checked = _when(item.get("checked"), zone, where)
        listed_days = item.get("days")
        if not isinstance(listed_days, dict) or not listed_days:
            raise ByHandError(f"{where}: no days. They go under a [copy.days] line, one per line")
        days: dict[date, DayEntry] = {}
        for key, value in listed_days.items():
            try:
                day = date.fromisoformat(str(key))
            except ValueError as error:
                raise ByHandError(f"{where}: {key!r} is not a date such as 2026-12-22") from error
            days[day] = _entry(value, f"{where}, {key}")
        copies.append(Copy(checked, days))
    return sorted(copies, key=lambda copy: copy.checked)


def take_in(copies: list[Copy], store: CouncilStore, zone: tzinfo) -> Copy | None:
    """Put the copies into ``store`` as reads of the council's page. Returns the newest one taken in, if any.

    A copy older than the last read the store already holds says nothing new,
    so it is passed over. One of the same moment is taken in again, which
    changes nothing.
    """
    newest = None
    for copy in copies:
        if store.last_read_at is not None and copy.checked < store.last_read_at:
            continue
        local = copy.checked.astimezone(zone)
        store.update(CouncilPage(days=dict(copy.days)), local.date(), local)
        newest = copy
    return newest
