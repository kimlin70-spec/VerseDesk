"""Build the public-holiday table for the calendar zone (Korea and Madagascar).

    pip install holidays==0.110
    python3 -I tools/build_holidays.py          # writes versedesk/data/holidays.json
    python3 -I tools/build_holidays.py --check  # verify the committed file is up to date

The dates are never typed by hand: they come from the `holidays` package (python-holidays,
MIT licence), which computes the lunar holidays (설날, 추석, 부처님오신날), Easter-based ones
and substitute holidays (대체 휴일).  The app itself does not need the package: it only
reads the small JSON table.  Holidays announced later (e.g. a one-off temporary holiday or
an election not yet in the package) are not in the table.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "versedesk" / "data" / "holidays.json"
FIRST_YEAR = 2025
LAST_YEAR = 2035
COUNTRIES = (("KR", "ko"), ("MG", "en_US"))  # (country, language of the names)


def build() -> str:
    import holidays  # only needed here, not in the app

    table: dict[str, object] = {
        "source": f"python-holidays {holidays.__version__} (https://github.com/vacanza/holidays)",
        "years": [FIRST_YEAR, LAST_YEAR],
    }
    for code, language in COUNTRIES:
        days = holidays.country_holidays(code, years=range(FIRST_YEAR, LAST_YEAR + 1), language=language)
        table[code] = {d.isoformat(): name for d, name in sorted(days.items())}
    return json.dumps(table, ensure_ascii=False, indent=0, sort_keys=False) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text = build()
    if args.check:
        if OUT.read_text(encoding="utf-8") != text:
            print(f"{OUT} is out of date: run tools/build_holidays.py", file=sys.stderr)
            return 1
        print("holidays.json is up to date")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
