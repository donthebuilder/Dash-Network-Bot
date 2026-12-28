#!/usr/bin/env python3
"""What nfl.yml may publish, decided from what the build said (2026-12-28).

    verify_nfl_slate.py --dir public/data/current --slate built|none|unreadable

'built'       a slate was priced: nfl_week.json must be there, with players, games and real clubs, or nothing is published.
'none'        there was nothing to price (every listed game is over, or the next round has no clubs yet). NOT a failure: the grades this run made go
              out, and the published slate stays because publish_data.sh keeps every file a run did not write. A slate file on disk is refused.
anything else the build did not say, or could not read the schedule: refused, as a missing nfl_week.json always was.

Until this script the step refused every run with no nfl_week.json, so after the last listed game of a season the grades of the same run were lost.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SLATE_FILES = ("nfl_week.json", "nfl_picks.json", "nfl_meta.json", "nfl_game_calls.json")


def verdict(cur: Path, slate: str) -> tuple[bool, str]:
    """(may this run publish, the line that says so)."""
    week = cur / "nfl_week.json"
    if slate == "none":
        there = [n for n in SLATE_FILES if (cur / n).exists()]
        if there:
            return False, f"the build says there is no slate to price, but {', '.join(there)} is on disk -- refusing to publish it"
        return True, "NO SLATE TO PRICE: the published slate stays as it is, and what this run graded is published"
    if slate != "built":
        return False, f"the build did not price a slate (it said {slate or 'nothing'!r}) -- refusing to publish"
    if not week.exists():
        return False, "nfl_week.json was never written"
    d = json.loads(week.read_text(encoding="utf-8"))
    players, games = d.get("players") or [], d.get("games") or []
    line = f"{len(players)} players, {len(games)} games, mode={d.get('mode')}"
    if not players:
        return False, f"{line} -- refusing to publish: zero players"
    if any(str(g.get(side) or "TBD").upper() == "TBD" for g in games for side in ("home", "away")):
        return False, f"{line} -- refusing to publish: a game has no clubs yet"
    return True, line


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="public/data/current")
    ap.add_argument("--slate", default="")
    a = ap.parse_args()
    ok, line = verdict(Path(a.dir), a.slate)
    print(line if ok else f"::error::{line}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
