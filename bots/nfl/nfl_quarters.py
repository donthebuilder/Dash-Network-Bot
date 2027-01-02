#!/usr/bin/env python3
"""nfl_quarters.py: what each man did in each quarter, counted from the play-by-play (2027-01-02, the quarter and half chips on TUDDY's player page).

One file a club, nfl_quarters_<TEAM>.json, so a player page downloads only his club's:
  {"team", "fields": [...], "players": {player_id: {"2026-3": {"1": [one number a field], "5": [...]}}}}
A quarter in which he had nothing is left out; a game with {} is one he played and did nothing countable in. Period 5 is overtime.

THE RULE THAT KEEPS IT HONEST: a man's game is written only when its periods add up to the box score (the same weekly stats nfl_logs.json is built from)
on every field. A lateral the play-by-play splits differently, a stat correction: that game is left out, never a near number. The site leaves a game with no
entry out of a quarter's count rather than reading it as zero. Counts only: no pick, no score, nothing that ranks.
"""
from __future__ import annotations

import json
from pathlib import Path

import nflreadpy as nfl
import polars as pl

import nfl_gamelog

FIELDS = ["rec", "tgt", "recyd", "car", "ruyd", "payd", "td", "patd", "int", "kick"]
# field -> the weekly stats' own columns it must match
BOX = {"rec": ["receptions"], "tgt": ["targets"], "recyd": ["receiving_yards"], "car": ["carries"], "ruyd": ["rushing_yards"],
       "payd": ["passing_yards"], "td": ["receiving_tds", "rushing_tds"], "patd": ["passing_tds"], "int": ["passing_interceptions"], "kick": []}


def _pbp(season: int) -> pl.DataFrame:
    return nfl.load_pbp(seasons=[season])


def period_rows(pbp: pl.DataFrame) -> dict:
    """{(player_id, week): {period: {field: n}}} from one season's play-by-play. Two-point tries are nobody's stats."""
    p = pbp.filter(pl.col("two_point_attempt").fill_null(0) == 0)
    out: dict = {}

    def add(who: str, by: dict[str, pl.Expr], where: pl.Expr) -> None:
        g = (p.filter(where & pl.col(who).is_not_null() & pl.col("qtr").is_not_null())
              .group_by(who, "week", "qtr")
              .agg(*[e.fill_null(0).sum().alias(k) for k, e in by.items()]))
        for r in g.iter_rows(named=True):
            row = out.setdefault((r[who], int(r["week"])), {}).setdefault(int(r["qtr"]), dict.fromkeys(FIELDS, 0))
            for k in by:
                row[k] += int(r[k])

    passing = pl.col("pass_attempt") == 1
    add("receiver_player_id", {"tgt": pl.col("play_id").is_not_null(), "rec": pl.col("complete_pass"), "recyd": pl.col("receiving_yards"),
                               "td": pl.col("pass_touchdown")}, passing)
    add("passer_player_id", {"payd": pl.col("passing_yards"), "patd": pl.col("pass_touchdown"), "int": pl.col("interception")}, passing)
    add("rusher_player_id", {"car": pl.col("play_id").is_not_null(), "ruyd": pl.col("rushing_yards"), "td": pl.col("rush_touchdown")}, pl.col("rush_attempt") == 1)
    add("kicker_player_id", {"kick": (pl.col("field_goal_result") == "made").fill_null(False).cast(pl.Int64) * 3
                             + (pl.col("extra_point_result") == "good").fill_null(False).cast(pl.Int64)},
        (pl.col("field_goal_attempt") == 1) | (pl.col("extra_point_attempt") == 1))
    # a lateral: the yards (and a touchdown) go to the man who took it, with no catch or carry of his own
    add("lateral_receiver_player_id", {"recyd": pl.col("lateral_receiving_yards")}, passing)
    add("lateral_rusher_player_id", {"ruyd": pl.col("lateral_rushing_yards")}, pl.col("rush_attempt") == 1)
    return out


def box_rows(weekly: pl.DataFrame) -> dict:
    """{(player_id, week): (team, {field: n})} from the weekly player stats. Kicking points are the kicker's made field goals and extra points."""
    out: dict = {}
    for r in weekly.iter_rows(named=True):
        want = {k: int(round(sum(float(r.get(c) or 0) for c in cols))) for k, cols in BOX.items() if cols}
        want["kick"] = int((r.get("fg_made") or 0) * 3 + (r.get("pat_made") or 0))
        out[(r["player_id"], int(r["week"]))] = (r.get("team"), want)
    return out


def season_games(season: int, pbp: pl.DataFrame, weekly: pl.DataFrame, ids: set) -> tuple[dict, int, int]:
    """-> ({player_id: {"season-week": {period: [fields]}}}, games written, games left out) for the men in `ids`."""
    periods, boxes = period_rows(pbp), box_rows(weekly)
    weeks_in_pbp = set(pbp["week"].unique().to_list())
    out: dict = {}
    kept = dropped = 0
    for (pid, week), (_team, want) in boxes.items():
        if pid not in ids or week not in weeks_in_pbp:
            continue
        mine = periods.get((pid, week), {})
        if any(sum(row[k] for row in mine.values()) != want[k] for k in FIELDS):
            dropped += 1
            continue
        kept += 1
        out.setdefault(pid, {})[f"{season}-{week}"] = {str(q): [row[k] for k in FIELDS] for q, row in sorted(mine.items()) if any(row.values())}
    return out, kept, dropped


def build(seasons: list[int], teams: dict[str, str]) -> dict:
    """teams: {player_id: his club now}. -> {club: {"team", "fields", "players"}}; {} when no season could be read."""
    players: dict = {}
    for s in seasons:
        try:
            weekly = nfl_gamelog._weekly(s)
            post = nfl_gamelog._weekly_post(s)
            if not post.is_empty():
                weekly = pl.concat([weekly, post], how="diagonal_relaxed")
            got, kept, dropped = season_games(s, _pbp(s), weekly, set(teams))
        except Exception as exc:   # a season that cannot be read is left out, never zeros
            print(f"  quarters: no {s} ({type(exc).__name__}: {exc})")
            continue
        print(f"  quarters {s}: {kept} player games, {dropped} left out (periods did not add up to the box)")
        for pid, games in got.items():
            players.setdefault(pid, {}).update(games)
    clubs: dict = {}
    for pid, games in players.items():
        clubs.setdefault(teams[pid], {})[pid] = games
    return {t: {"team": t, "fields": FIELDS, "players": v} for t, v in clubs.items()}


def write(seasons: list[int], teams: dict[str, str], out_dir: Path, prefix: str = "nfl_") -> int:
    """{prefix}quarters_<TEAM>.json, one a club; a club with nothing read keeps its published file."""
    clubs = build(seasons, teams)
    for t, body in clubs.items():
        (Path(out_dir) / f"{prefix}quarters_{t}.json").write_text(json.dumps(body, separators=(",", ":")))
    return len(clubs)
