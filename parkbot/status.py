"""Decide what to say about each day, and how sure we are.

For every day there are four possible grounds, best first:

* ``council``: the day is on the council's page. Trusted.
* ``usual``:   the page does not cover the day, so the usual weekly pattern
               stands in. Clearly marked as not confirmed.
* ``rough``:   the usual pattern itself is only a guess (see schedule.toml).
* ``none``:    nothing to go on.

A closure notice on the council's page (turf works, for example) overrides
all of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .pattern import Season, usual_for
from .store import CouncilStore
from .timeparse import MINUTES_PER_DAY, Slot, merge

# After this many days without a successful read, council data is called out as old.
_FRESH_DAYS = 1
# While the times are copied by hand (config.toml, council.read), somebody looks at the
# council's page about once a month, so a copy is old only after a month and a bit.
_FRESH_DAYS_BY_HAND = 35


@dataclass(frozen=True)
class DayPlan:
    day: date
    slots: tuple[Slot, ...]  # booked periods, sorted, not overlapping
    basis: str  # "council", "usual", "rough" or "none"
    closed: bool = False  # closed all day by a council notice
    label: str = ""  # "Maintenance", or the words of the closure notice
    note: str = ""  # one sentence for people: where this comes from
    why: str = ""  # only when the day is not confirmed: why the council's page does not settle it
    stale: bool = False  # from the council's page, but the page has not been read for more than a day

    @property
    def confirmed(self) -> bool:
        return self.basis == "council"

    @property
    def known(self) -> bool:
        return self.basis != "none"


def short_date(day: date) -> str:
    """``Fri 20 Nov``"""
    return f"{day:%a} {day.day} {day:%b}"


def long_date(day: date) -> str:
    """``31 October``"""
    return f"{day.day} {day:%B}"


def _closure_for(day: date, store: CouncilStore, day_start: int, lights_off: int) -> tuple[bool, tuple[Slot, ...], str]:
    """How council closure notices affect ``day``: (closed all day, closed periods, notice text)."""
    midnight = datetime(day.year, day.month, day.day)
    closed_slots: list[Slot] = []
    text = ""
    for closure in store.closures:
        start = max(closure.start, midnight)
        end = min(closure.end, midnight + timedelta(days=1))
        if end <= start:
            continue
        first = int((start - midnight).total_seconds() // 60)
        last = int((end - midnight).total_seconds() // 60)
        if last <= day_start or first >= lights_off:
            continue  # only touches the small hours
        closed_slots.append(Slot(first, min(last, MINUTES_PER_DAY)))
        text = text or closure.text
    merged = merge(closed_slots)
    all_day = any(slot.start <= day_start and slot.end >= lights_off for slot in merged)
    return all_day, merged, text


def _why_not_confirmed(day: date, store: CouncilStore) -> str:
    latest = store.latest_day
    if latest is None:
        return "The council's page could not be read."
    if day > latest:
        return f"The council's page only goes up to {long_date(latest)}."
    return "The council's page does not list this day."


def plan_day(
    day: date,
    store: CouncilStore,
    seasons: list[Season],
    today: date,
    day_start: int = 6 * 60,
    lights_off: int = 22 * 60,
    by_hand: bool = False,
) -> DayPlan:
    """Work out one day. ``by_hand``: the council's times are copied by hand, about once a month."""
    closed, closed_slots, closure_text = _closure_for(day, store, day_start, lights_off)
    if closed:
        return DayPlan(day, (Slot(0, MINUTES_PER_DAY),), "council", True, closure_text, "From a notice on the council's page.")

    entry = store.days.get(day)
    if entry is not None:
        note = "From the council's schedule."
        fresh_days = _FRESH_DAYS_BY_HAND if by_hand else _FRESH_DAYS
        stale = bool(store.last_read and (today - store.last_read).days > fresh_days)
        if stale:
            note = f"From the council's schedule, last read on {short_date(store.last_read)}."
        label = entry.label or (closure_text if closed_slots else "")
        return DayPlan(day, merge(list(entry.slots) + list(closed_slots)), "council", False, label, note, stale=stale)

    usual = usual_for(day, store.days, seasons)
    if usual is not None:
        why = _why_not_confirmed(day, store)
        if usual.rough:
            return DayPlan(
                day,
                merge(list(usual.slots) + list(closed_slots)),
                "rough",
                False,
                closure_text if closed_slots else "",
                f"Rough guide only, based on {usual.source}. {why}",
                f"Based on {usual.source}. {why}",
            )
        return DayPlan(
            day,
            merge(list(usual.slots) + list(closed_slots)),
            "usual",
            False,
            closure_text if closed_slots else "",
            f"Usual pattern only, not confirmed. {why}",
            why,
        )

    if closed_slots:
        return DayPlan(day, closed_slots, "council", False, closure_text, "From a notice on the council's page.")
    why = _why_not_confirmed(day, store)
    return DayPlan(day, (), "none", False, "", f"No booking information for this day. {why}", why)


def plan_days(
    first: date,
    count: int,
    store: CouncilStore,
    seasons: list[Season],
    day_start: int = 6 * 60,
    lights_off: int = 22 * 60,
    by_hand: bool = False,
) -> list[DayPlan]:
    return [
        plan_day(first + timedelta(days=offset), store, seasons, first, day_start, lights_off, by_hand)
        for offset in range(count)
    ]


# --------------------------------------------------------------------------
# Free time
# --------------------------------------------------------------------------


def free_windows(slots: tuple[Slot, ...], from_minute: int, until_minute: int) -> list[tuple[int, int]]:
    """The gaps between bookings from ``from_minute`` to ``until_minute``, as (start, end) pairs."""
    windows: list[tuple[int, int]] = []
    cursor = from_minute
    for slot in slots:
        if slot.end <= cursor:
            continue
        if slot.start > cursor:
            windows.append((cursor, min(slot.start, until_minute)))
        cursor = max(cursor, slot.end)
        if cursor >= until_minute:
            break
    if cursor < until_minute:
        windows.append((cursor, until_minute))
    return [(start, end) for start, end in windows if end - start >= 15]
