"""
Unit parsing helpers shared by the web UI, the API sidecar, and any future
frontend.  Keeping a single canonical feet-inches parser here avoids drift
between app.py and the API.

parse_ft_in("5'-6\"")   -> 5.5      (decimal feet)
parse_ft_in("5'-11 3/8") -> 5.9479…
parse_ft_in("5.5")       -> 5.5
parse_ft_in("")          -> None
"""

from __future__ import annotations

import re

# Separator between feet and inches: ' (straight or unicode prime) and/or -
_SEP = r"(?:['′]\s*-?\s*|-\s*)"


def parse_ft_in(s) -> float | None:
    """Parse a feet-inches string to decimal feet.

    Accepted formats:  5'-6"  5'6  5-6  5' 6"  5.5  5'-11 3/8"  0
    Returns None if the string cannot be parsed.
    """
    if s is None:
        return None
    # Already numeric — pass straight through.
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip().rstrip('"\'').strip()
    if not s:
        return None
    # Plain number (decimal feet)
    try:
        return float(s)
    except ValueError:
        pass
    # Feet-inches with fractional inches:  5'-11 3/8  or  2'-11 3/8
    m = re.match(r"(\d+)\s*" + _SEP + r"(\d+)\s+(\d+)/(\d+)", s)
    if m:
        return int(m.group(1)) + (int(m.group(2)) + int(m.group(3)) / int(m.group(4))) / 12.0
    # Feet-inches:  5'-6  or  5'6  or  5-6
    m = re.match(r"(\d+)\s*" + _SEP + r"(\d+(?:\.\d+)?)\s*$", s)
    if m:
        return int(m.group(1)) + float(m.group(2)) / 12.0
    # Just feet with optional tick:  5'  or  5
    m = re.match(r"(\d+(?:\.\d+)?)\s*['′]?\s*$", s)
    if m:
        return float(m.group(1))
    return None
