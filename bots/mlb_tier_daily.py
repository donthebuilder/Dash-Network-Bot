#!/usr/bin/env python3
"""mlb_tier_daily.py -- THE DAILY RUN OF THE BASEBALL TIER STATE (2026-12-19, Donovan: "Build workflow").

bots/mlb_tier_inputs.py holds the state and can seed it or add a day. THIS file is the one thing the workflow (.github/workflows/mlb-tier-state.yml) runs each
morning: it decides what the state needs, does exactly that, and proves the result, so the workflow stays a thin shell and the decision is a tested function.

WHAT IT DOES, for a game day D (the day that just ended):
  no state file for D's season          -> SEED it through D (a cold start: every batted ball since 2024, last season's priors, this season to D). Opening week.
  state through before D                -> ADVANCE it day by day to D (one day on a normal morning, a run of days after a missed one; a day is added only once
                                           every game of it is final, so a run that is too early fails and the backup slot does it).
  state already through D (or later)    -> SKIP. A second slot of the same morning is a no-op.
Then it READS THE FILE BACK and checks it: the version, that `through` is D, that the state holds hitters and a prior. A state that fails the check is not
published (the workflow stops before the push), so the bot never reads half a file.

DOES NOT harvest the batted-ball files: bots/backfill_bbe_history.py does (the workflow runs it first for D, which skips a day already on disk). A day whose
file is still missing is added without it and recorded in the state's `bbe_missing`; bots/mlb_tiers.py reads a missing day as less power data, never as zeros.

THE STATE FILE: <root>/state_<season>.json.gz, public data, no pick in it. The workflow keeps it on the bbe-history branch under public/data/current/mlb_tiers/
and bots/mlb_dashboard.py reads it from there (MLB_TIER_STATE) only when MLB_TIER_PICKS=on.

    python3 bots/mlb_tier_daily.py --day 2027-04-02 --root _data/public/data/current/mlb_tiers --bbe-dir _data/public/data/current/bbe_history --cache-dir "$RUNNER_TEMP/tiercache"
    python3 bots/mlb_tier_daily.py --fresh-for 2027-04-03 --root public/data/current/mlb_tiers      # the slate job's check: exit 1 unless through 04-02
    (--mode seed | advance forces one; the default auto decides. Writes action=<seed|advance|skip> and changed=<true|false> to $GITHUB_OUTPUT when it is set.)
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Callable, Optional

import mlb_tier_inputs as ti

SEED_FIRST_YEAR = 2024     # the power and pitch-type tables read every regular-season batted ball since 2024 (the deep dive's window)


def state_file(root: str, season: int) -> str:
    return os.path.join(root, f"state_{season}.json.gz")


def decide(path: str, day: str, mode: str = "auto") -> str:
    """'seed', 'advance' or 'skip' for a state file and a game day. `mode` forces seed or advance (a forced advance with no file is refused: say seed)."""
    if mode not in ("auto", "seed", "advance"):
        raise ValueError(f"mode {mode!r}")
    if mode == "seed":
        return "seed"
    if not os.path.exists(path):
        if mode == "advance":
            raise FileNotFoundError(f"{path} does not exist: run with --mode seed (or auto) first")
        return "seed"
    through = ti.read_state(path).get("through")
    return "skip" if (through and through >= day) else "advance"


def check(path: str, day: str) -> dict:
    """Read the file back and prove it is the state the bot may read. Returns a one-line summary dict; raises on anything wrong."""
    st = ti.read_state(path)
    if st.get("through") != day:
        raise ValueError(f"state is through {st.get('through')}, not {day}")
    if not st.get("prior", {}).get("ready"):
        raise ValueError("the last-season priors are not frozen in the state")
    if len(st.get("bat", {})) < 1 or len(st.get("pit", {})) < 1:
        raise ValueError("the state holds no hitters or no pitchers")
    return {"through": st["through"], "season": st["season"], "batters": len(st["bat"]), "pitchers": len(st["pit"]),
            "hitters_with_box": len(st.get("bx", {})), "bbe_missing": len(st.get("bbe_missing", [])), "bytes": os.path.getsize(path)}


def fresh_for(path: str, slate_day: str) -> None:
    """Raise unless the state at `path` is through the day BEFORE `slate_day` (what a slate's inputs are meant to read). A state one day short (the morning run
    failed) is refused rather than read: the bot then names nobody, the same as a missing file, never an input that skipped a day."""
    from datetime import date, timedelta
    want = (date.fromisoformat(slate_day) - timedelta(days=1)).isoformat()
    through = ti.read_state(path).get("through")
    if through != want:
        raise ValueError(f"the state is through {through}, a {slate_day} slate needs it through {want}")


def run(day: str, root: str, bbe_dir: str, fetch: "ti.Fetcher", mode: str = "auto", log: Callable[[str], None] = print,
        seed_first_year: int = SEED_FIRST_YEAR) -> str:
    """Do what the state needs for `day`; returns the action taken ('seed', 'advance', 'skip'). Raises (and writes nothing) on any failure."""
    season = int(day[:4])
    path = state_file(root, season)
    action = decide(path, day, mode)
    if action == "skip":
        log(f"skip: the {season} state is already through {day}")
        return action
    if action == "seed":
        st = ti.seed(season, day, bbe_dir, fetch, first_year=seed_first_year, log=log)
    else:
        st = ti.read_state(path)
        ti.advance_to(st, day, bbe_dir, fetch, log=log)
    ti.write_state(st, path)
    log(f"{action}: {check(path, day)}")
    return action


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--day", help="the game day that just ended (YYYY-MM-DD)")
    ap.add_argument("--root", required=True, help="the folder that holds state_<season>.json.gz")
    ap.add_argument("--bbe-dir")
    ap.add_argument("--cache-dir")
    ap.add_argument("--mode", default="auto", choices=["auto", "seed", "advance"])
    ap.add_argument("--fresh-for", help="a slate day: only check the state is through the day before it (exit 1 if not); changes nothing")
    a = ap.parse_args(argv)
    if a.fresh_for:
        try:
            fresh_for(state_file(a.root, int(a.fresh_for[:4])), a.fresh_for)
        except Exception as e:
            print(f"::warning::mlb tier state is not fresh for {a.fresh_for}: {e}")
            return 1
        return 0
    if not (a.day and a.bbe_dir and a.cache_dir):
        ap.error("--day, --bbe-dir and --cache-dir are needed to run")
    try:
        action = run(a.day, a.root, a.bbe_dir, ti.Fetcher(a.cache_dir), a.mode)
    except Exception as e:   # the workflow goes red and nothing is published
        print(f"::error::mlb tier state, {a.day}: {e}")
        return 1
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"action={action}\nchanged={'false' if action == 'skip' else 'true'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
