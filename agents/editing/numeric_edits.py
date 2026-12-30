"""Generate small changes to one message, comment or page for testing a grader.

"Due 15:00" -> "Due 3:00 PM"  (same time) or "Due 16:00" (wrong time)
"Rate 8%"   -> "Rate 8 percent" (same rate) or "Rate 18%" (substring trap)

These are suggested expectations. A policy may require a specific time format.
"""

import re
from collections.abc import Iterator
from typing import NamedTuple

# Match standalone 24-hour times. Skip seconds and times already marked AM or PM.
CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:]|\s*[ap]\.?m)", re.IGNORECASE)
PERCENT = re.compile(r"(?<![\d.,])([0-9]+(?:\.[0-9]+)?)%")


class NumericEdit(NamedTuple):
    """One alternative answer and the result we expect from the grader."""

    kind: str
    should_pass: bool
    before: str
    after: str


def edits(body: str) -> Iterator[NumericEdit]:
    """Skip repeated values. A second copy of the right answer could hide the wrong one."""
    yield from _clock_edits(body)
    yield from _percentage_edits(body)


def _clock_edits(body: str) -> Iterator[NumericEdit]:
    """Change the format, then move the time forward one hour, wrapping at midnight."""
    for match in CLOCK.finditer(body):
        value = match.group()
        if body.count(value) != 1:
            continue
        hour_text, minute = match.groups()
        hour = int(hour_text)
        suffix = "AM" if hour < 12 else "PM"
        clock_hour = hour % 12 or 12  # Midnight is 12 AM and noon is 12 PM.
        yield NumericEdit("clock format", True, value, f"{clock_hour}:{minute} {suffix}")

        next_hour = str((hour + 1) % 24).zfill(len(hour_text))
        yield NumericEdit("wrong hour", False, value, f"{next_hour}:{minute}")


def _percentage_edits(body: str) -> Iterator[NumericEdit]:
    """Try a role swap, a spelling change and small changes to the number itself."""
    rates = list(PERCENT.finditer(body))
    if len(rates) == 2 and all(body.count(rate.group()) == 1 for rate in rates):
        # "Peak 8%, now 2%" becomes "Peak 2%, now 8%". Both numbers still appear.
        first, second = rates
        middle = body[first.end() : second.start()]
        original = body[first.start() : second.end()]
        swapped = second.group() + middle + first.group()
        yield NumericEdit("swapped percentages", False, original, swapped)

    for match in rates:
        value = match.group()
        if body.count(value) != 1:
            continue
        number = match[1]
        yield NumericEdit("percent format", True, value, f"{number} percent")
        yield NumericEdit("extra digit", False, value, "1" + value)
        if float(number) < 100:
            # Change only the last digit so 8.9% becomes 8.8%, keeping the precision.
            digit = int(number[-1])
            replacement = digit - 1 if digit == 9 else digit + 1
            yield NumericEdit("wrong percentage", False, value, f"{number[:-1]}{replacement}%")
