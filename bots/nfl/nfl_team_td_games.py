#!/usr/bin/env python3
"""nfl_team_td_games.py -- every club's touchdowns, game by game, from the league's full weekly player stats.

Written by the current-week build (nfl_bot.py) as nfl_team_td_games.json, beside nfl_logs.json. Box-score counts only: no pick, no score, no
model number, no player. It ships plain.

WHY IT IS ITS OWN FILE. nfl_logs.json carries only the men on this week's slate who have three games or more, which is right for a player's chart
and wrong for a club's total: the touchdowns of everybody else (a man who left, a man on a bye, a man with two games) are not in it. This file adds up
the same weekly stats BEFORE either cut. nfl_gamelog has already read them for the logs, so this downloads nothing.

SHAPE
  { "season": 2026, "seasons": { "2025": 544, "2026": 456 }, "rows": [ { "s", "w", "tm", "opp", "td", "st", "def", "fum" }, ... ] }
  `seasons` = rows held for each season. A season that could not be read, or has no game yet, is not listed: absent, never zero.
  One row a club a game, regular season, last season and this one, oldest first. s, w, tm, opp and td are the names nfl_logs.json uses for season,
  week, club and opponent. A game the stats do not have yet has no row, so a missing row means "not known", never "no touchdowns".

WHAT EACH COUNT IS (the scoring club's; no touchdown is in two of them, and the four add up to every touchdown the club scored)
  td    rushing + receiving touchdowns. A passing touchdown is the catch, counted once. (rushing_tds + receiving_tds)
  st    special teams: a kickoff or punt return, or a blocked or missed kick run back. (special_teams_tds)
  def   an interception returned for a touchdown. (def_tds)
  fum   a fumble recovered for a touchdown, by EITHER side of the ball: the defense's own scores, and the rare one an offense recovers itself.
        (fumble_recovery_tds)
  st, def and fum are left off every row of a season whose stats do not carry that column.
  Checked 2026-12-26 against the play-by-play, 2025 and every 2026 game played so far: the four sum to the club's touchdowns in 1,000 of 1,000 club games.
"""
from __future__ import annotations

import json
from pathlib import Path

import polars as pl

import nfl_gamelog

NAME = "team_td_games.json"
EXTRA = {"st": "special_teams_tds", "def": "def_tds", "fum": "fumble_recovery_tds"}


def season_rows(d: pl.DataFrame, season: int) -> list[dict]:
    """One row a club a game from the weekly player stats (nfl_gamelog._weekly: regular season, every player)."""
    extra = {k: c for k, c in EXTRA.items() if c in d.columns}
    g = (d.filter(pl.col("team").is_not_null() & pl.col("opponent_team").is_not_null())
          .group_by("week", "team", "opponent_team")
          .agg((pl.col("rushing_tds").fill_null(0) + pl.col("receiving_tds").fill_null(0)).sum().alias("td"),
               *[pl.col(c).fill_null(0).sum().alias(k) for k, c in extra.items()])
          .sort("week", "team"))
    return [{"s": int(season), "w": int(r["week"]), "tm": r["team"], "opp": r["opponent_team"], "td": int(r["td"]),
             **{k: int(r[k]) for k in extra}} for r in g.iter_rows(named=True)]


def build(season: int) -> dict:
    rows: list[dict] = []
    seasons: dict = {}
    for s in (season - 1, season):
        try:
            got = season_rows(nfl_gamelog._weekly(s), s)
        except Exception as exc:   # a season nflverse has not opened yet, or a failed read: not listed, never zeros
            print(f"  club touchdowns: no {s} ({type(exc).__name__}: {exc})")
            continue
        if got:
            seasons[str(s)] = len(got)
            rows += got
    return {"season": int(season), "seasons": seasons, "rows": rows}


def write(season: int, out: Path, prefix: str = "nfl_") -> Path | None:
    """Write the file, or nothing at all when last season is missing: the published copy stands rather than half a file."""
    body = build(season)
    if str(season - 1) not in body["seasons"]:
        return None
    path = Path(out) / f"{prefix}{NAME}"
    path.write_text(json.dumps(body, separators=(",", ":")))
    return path
