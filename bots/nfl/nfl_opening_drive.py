#!/usr/bin/env python3
"""nfl_opening_drive.py -- who touches the ball on his club's FIRST offensive drive of a game.

Written by the current-week build (nfl_bot.py) as nfl_opening_drive.json, beside nfl_week.json. Season totals of public play-by-play facts, keyed on
the same player id nfl_week.json uses. It reuses the play-by-play frame the build already holds (nfl_field._pbp), so it costs no extra download.

  chances  carries + targets on the first drive of each game, summed over the regular season
  touches  carries + catches on the first drive of each game, summed over the regular season
  targets  passes thrown to him on it, caught or not (an intercepted pass is a target)
  rz       the touches that started at the opponent's 20 or closer
  games    games in which a play names him as the runner or the receiver at any point. A man who dressed and never got the ball has no row for that game.

THE FIRST DRIVE is a club's first possession with a run or a pass on it. A possession ends when the ball changes hands or on a punt, a field goal try or
a kickoff (a muffed punt the kicking club recovers starts a new drive). Kneel-downs and spikes are not plays here, so a possession of kneel-downs only,
or a kick return with no snap after it, is skipped. A turnover on the first snap (a pick-six, a lost fumble) IS the whole first drive: the carry or the
target counts and the club's next possession does not. A two-point try is not part of a drive.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import polars as pl

COLUMNS = ["game_id", "season_type", "week", "posteam", "play_type", "down", "yardline_100", "complete_pass", "rusher_player_id", "receiver_player_id"]
SNAPS = ("run", "pass")
KICKS = ("punt", "field_goal", "kickoff")


def first_drives(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """One game's plays in order -> {club: the runs and passes of its first offensive drive}."""
    out: dict[str, list[dict[str, Any]]] = {}
    club, drive = None, []
    for r in rows:
        team = r["posteam"]
        if not team:
            continue
        if team != club:
            club, drive = team, []
        if r["play_type"] in KICKS:
            drive = []
        elif r["play_type"] in SNAPS and r["down"] is not None:      # a two-point try has no down
            drive.append(r)
            out.setdefault(club, drive)                              # the club's first; a later drive never replaces it
    return out


def build(plays: pl.DataFrame, season: int, built_at: str | None = None) -> dict[str, Any] | None:
    """The file's body, or None when there is no regular-season play yet."""
    order = next((c for c in ("order_sequence", "play_id") if c in plays.columns), None)
    p = plays.filter(pl.col("season_type") == "REG")
    if order:
        p = p.sort(["game_id", order], maintain_order=True)
    if p.is_empty():
        return None
    through = int(p["week"].max())
    men: dict[str, dict[str, int]] = {}
    for _, g in p.select(COLUMNS).group_by("game_id", maintain_order=True):
        rows = g.to_dicts()
        for pid in {r[c] for r in rows for c in ("rusher_player_id", "receiver_player_id") if r[c]}:
            men.setdefault(pid, {"games": 0, "chances": 0, "touches": 0, "targets": 0, "rz": 0})["games"] += 1
        for drive in first_drives(rows).values():
            for r in drive:
                carry = r["play_type"] == "run"
                pid = r["rusher_player_id"] if carry else r["receiver_player_id"]
                if not pid:                                          # a sack or a throwaway
                    continue
                m = men[pid]
                m["chances"] += 1
                m["targets"] += 0 if carry else 1
                if carry or r["complete_pass"] == 1:
                    m["touches"] += 1
                    m["rz"] += 1 if r["yardline_100"] is not None and r["yardline_100"] <= 20 else 0
    return {
        "season": int(season),
        "through_week": through,
        "built_at": built_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "players": {k: men[k] for k in sorted(men)},
    }


def write(season: int, out: Path, prefix: str = "nfl_", plays: pl.DataFrame | None = None) -> Path | None:
    """Write <prefix>opening_drive.json. With no play-by-play for the season yet it writes nothing, so the last good file stays."""
    if plays is None:
        import nfl_field
        plays = nfl_field._pbp(season)
    body = build(plays, season)
    if not body or not body["players"]:
        return None
    path = Path(out) / f"{prefix}opening_drive.json"
    path.write_text(json.dumps(body, separators=(",", ":")))
    return path
