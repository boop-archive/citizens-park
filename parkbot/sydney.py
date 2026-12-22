"""The council's page, by way of a small program in Sydney.

Since Fri 11 Dec 2026 the council's website turns away requests from outside
Australia, and GitHub's computers, where the daily check runs, are overseas.
So while ``config.toml`` holds a ``sydney_url``, the daily check asks that
program for the council's page. The program runs in Sydney, visits the page
once a day at most, and hands out the same copy for the rest of the day. Its
code is in ``supabase/functions/council-page/index.ts``.

This module unpacks its answer: the page, and the moment it was really read.
"""

from __future__ import annotations

import json
from datetime import datetime, tzinfo


class SydneyError(Exception):
    """The program in Sydney answered, but not with a copy of the council's page."""


def unpack(answer: str, zone: tzinfo) -> tuple[str, datetime]:
    """The council's page out of the program's answer, and when the program read it, in the zone's own time."""
    try:
        found = json.loads(answer)
        html, problem = found.get("html"), found.get("problem")
        read_at = datetime.fromisoformat(str(found.get("visited_at")))
        if read_at.tzinfo is None:
            raise ValueError("a time without its zone")
    except (ValueError, AttributeError) as error:
        raise SydneyError("the program in Sydney gave an answer that makes no sense") from error
    if not isinstance(html, str) or not html:
        raise SydneyError(f"asked from Sydney, {problem or 'the page came back empty'}")
    return html, read_at.astimezone(zone)
