#!/usr/bin/env python3
"""nfl_gamelog.py — per-game outcomes and hit rates against a line.

This is the prop-research primitive: not "he averages 4.6 receptions" but
"he cleared 4.5 in 7 of his last 10, and here is the bar for every one of
those games." An average hides the shape — two 12-catch games and eight
2-catch games average the same as ten 4-catch games and are not the same bet.

Produces, per player:
  · a chronological game log carrying every market's value
  · hit rates over L5 / L10 / L20 / this season / prior season, per market,
    against that market's default bar

The site draws the bars from the log, so changing the line re-grades in the
browser without another bot run — which is the whole point of shipping the
log rather than a precomputed percentage.
"""
from __future__ import annotations
import functools
import json
from pathlib import Path

import nflreadpy as nfl
import polars as pl

# market -> (column expression name, default bar)
MARKET_VALUE = {
    "TD":       ("g_td",    1),
    "REC_YDS":  ("g_recyd", 100),
    "REC":      ("g_rec",   4),
    "RUSH_YDS": ("g_ruyd",  100),
    "RUSH_ATT": ("g_car",   12),
    "PASS_YDS": ("g_payd",  300),
    "KICK_PTS": ("g_kick",  6),
}

WINDOWS = {"l5": 5, "l10": 10, "l20": 20}

# LOG-ONLY FIELDS (2026-10-20, site milestones): carried on every game row, but not a market -- no default
# bar and no `rates` block, so nothing that walks MARKET_VALUE or `rates` (the site's market tables) changes.
#   g_patd  passing TDs (the site's "career passing TDs" milestone and its hit rate)
# ADDITIVE (2026-11-03, Donovan: yes to targets in the log): targets drive the two strongest TUDDY card flags (targets up 20% over
# the last 3: +15% TDs; down 20%: -17%; 2024-25 nflverse, the site's lib/nfl/playerFlags.js).
#   g_int  interceptions thrown (2027-01-01, the site's research tabs), same rule: on the row, never a market
LOG_ONLY = {"g_patd": "passing_tds", "g_tgt": "targets", "g_int": "passing_interceptions"}
# ADDITIVE (2026-12-20, Donovan: red-zone targets a game, game by game, in TUDDY's splits and game log): red-zone targets
# (a target at or inside the opponent's 20) and red-zone carries, per player-week, from the play-by-play
# (nfl_features.usage). Not in the weekly stats file, so they join in _shape; a season whose play-by-play cannot be read
# carries NO g_rztgt / g_rzcar (absent, never zero), and the site draws no column.
PBP_ONLY = {"g_rztgt": "rz_tgt", "g_rzcar": "rz_car"}

_WD = {"Monday": "Mon", "Tuesday": "Tue", "Wednesday": "Wed", "Thursday": "Thu",
       "Friday": "Fri", "Saturday": "Sat", "Sunday": "Sun"}


@functools.lru_cache(maxsize=6)
def _sched(season: int) -> pl.DataFrame:
    return nfl.load_schedules(seasons=[season]).filter(pl.col("game_type") == "REG")


# THE PLAYOFFS, KEPT APART (2026-12-28). A man's playoff games go out in their own list, `post`, beside `log`: the same row shape, `w` 19-22
# (wild card, divisional, conference, Super Bowl). `log` and `rates` stay regular season only, so a season total, a hit rate, "games since his last
# touchdown" and every input read off `log` are exactly what they were; whoever wants the playoffs reads `post` on purpose. Absent = he has none.
@functools.lru_cache(maxsize=6)
def _sched_post(season: int) -> pl.DataFrame:
    return nfl.load_schedules(seasons=[season]).filter(pl.col("game_type").is_in(["WC", "DIV", "CON", "SB"]))


@functools.lru_cache(maxsize=6)
def _weekly_post(season: int) -> pl.DataFrame:
    return (nfl.load_player_stats(seasons=[season], summary_level="week")
              .filter(pl.col("season_type") == "POST"))


def game_context(season: int, sched=None) -> dict:
    """{(week, team): per-game facts}, from the nflverse schedule (`sched`: which half of it, _sched or _sched_post).

    Each fact comes straight from a schedule column (verified present in
    nflreadpy 0.1.5: gameday, weekday, location, home/away_score, home/away_rest,
    roof, surface). Nothing is guessed: a column that is null stays absent.

      d   game date, YYYY-MM-DD (the game's own date)
      h   1 home, 0 away; ABSENT at a neutral site (location == "Neutral")
      wd  kickoff weekday, 3 letters
      rf  roof     (outdoors / dome / closed / open)
      sf  surface  (grass / fieldturf / ...)
      r   result for THIS team, "W" / "L" / "T"; absent until the game has a score
      rs  rest days before the game (schedule home_rest / away_rest)
    """
    try:
        sc = (sched or _sched)(season)
    except Exception:
        return {}
    out: dict = {}
    for g in sc.iter_rows(named=True):
        hs, as_ = g.get("home_score"), g.get("away_score")
        for side in ("home", "away"):
            team = g.get(f"{side}_team")
            if not team or g.get("week") is None:
                continue
            c: dict = {}
            if g.get("gameday"):
                c["d"] = str(g["gameday"])
            if g.get("location") != "Neutral":
                c["h"] = 1 if side == "home" else 0
            if g.get("weekday") in _WD:
                c["wd"] = _WD[g["weekday"]]
            if g.get("roof"):
                c["rf"] = g["roof"]
            if g.get("surface"):
                c["sf"] = g["surface"]
            if hs is not None and as_ is not None:
                mine, theirs = (hs, as_) if side == "home" else (as_, hs)
                c["r"] = "W" if mine > theirs else ("L" if mine < theirs else "T")
            rest = g.get(f"{side}_rest")
            if rest is not None:
                c["rs"] = int(rest)
            out[(int(g["week"]), team)] = c
    return out


@functools.lru_cache(maxsize=6)
def _weekly(season: int) -> pl.DataFrame:
    return (nfl.load_player_stats(seasons=[season], summary_level="week")
              .filter(pl.col("season_type") == "REG"))


def _shape(season: int, weekly=None) -> pl.DataFrame:
    d = (weekly or _weekly)(season)
    cols = ["receiving_tds", "rushing_tds", "receiving_yards", "receptions",
            "rushing_yards", "carries", "passing_yards", "fg_made", "pat_made", "targets",
            *LOG_ONLY.values()]
    for c in cols:
        if c in d.columns:
            d = d.with_columns(pl.col(c).fill_null(0))
        else:
            d = d.with_columns(pl.lit(0).alias(c))
    pbp_cols: list[str] = []
    try:
        import nfl_features
        u = nfl_features.usage(season).select(["player_id", "week", *PBP_ONLY.values()])
        d = d.join(u, on=["player_id", "week"], how="left")
        d = d.with_columns([pl.col(c).fill_null(0) for c in PBP_ONLY.values()])
        pbp_cols = [pl.col(src).alias(dst) for dst, src in PBP_ONLY.items()]
    except Exception:
        pbp_cols = []
    return d.select([
        "player_id", "player_display_name", "position", "team", "opponent_team", "week",
        (pl.col("receiving_tds") + pl.col("rushing_tds")).alias("g_td"),
        pl.col("receiving_yards").alias("g_recyd"),
        pl.col("receptions").alias("g_rec"),
        pl.col("rushing_yards").alias("g_ruyd"),
        pl.col("carries").alias("g_car"),
        pl.col("passing_yards").alias("g_payd"),
        (pl.col("fg_made") * 3 + pl.col("pat_made")).alias("g_kick"),
        *[pl.col(src).alias(dst) for dst, src in LOG_ONLY.items()],
        *pbp_cols,
        pl.lit(season).alias("season"),
    ])


def _log_rows(rows: list[dict], ctx: dict) -> list[dict]:
    """His games as published, one row a game, in the order given."""
    return [{
        "s": int(r["season"]), "w": int(r["week"]),
        "opp": r["opponent_team"], "tm": r["team"],
        # ADDITIVE (2026-10-06): date / home-away / weekday / roof / surface /
        # result / rest, from the schedule. Old keys above are unchanged.
        **ctx.get(int(r["season"]), {}).get((int(r["week"]), r["team"]), {}),
        **{MARKET_VALUE[m][0]: round(float(r[MARKET_VALUE[m][0]] or 0), 1)
           for m in MARKET_VALUE},
        # ADDITIVE (2026-10-20): log-only fields (LOG_ONLY), same rounding
        **{dst: round(float(r[dst] or 0), 1) for dst in LOG_ONLY},
        # ADDITIVE (2026-12-20): red-zone targets / carries, only when the play-by-play was read for that season
        **{dst: int(r[dst] or 0) for dst in PBP_ONLY if dst in r},
    } for r in rows]


def playoff_logs(season: int) -> dict:
    """{player_id: [his playoff games of `season`, oldest first]}, or {} when there are none or they cannot be read. The newest season only: an
    earlier one would be weight in a file every phone downloads, for games no page asks for."""
    try:
        if _weekly_post(season).is_empty():
            return {}
        rows = _shape(season, _weekly_post).sort(["player_id", "week"]).to_dicts()
        ctx = {season: game_context(season, _sched_post)}
    except Exception as exc:
        print(f"  game logs: no {season} playoffs ({type(exc).__name__}: {exc})")
        return {}
    out: dict = {}
    for r in rows:
        out.setdefault(r["player_id"], []).extend(_log_rows([r], ctx))
    return out


def build(seasons: list[int], min_games: int = 3) -> dict:
    """{player_id: {"log": [...], "rates": {market: {window: [hits, n]}}, "post": [playoff games, only when he has one]}}"""
    frames = []
    for s in seasons:
        try:
            frames.append(_shape(s))
        except Exception:
            continue
    if not frames:
        return {}
    d = pl.concat(frames).sort(["player_id", "season", "week"])
    ctx = {s_: game_context(s_) for s_ in seasons}
    post = playoff_logs(max(seasons))

    out: dict = {}
    for pid, grp in d.group_by("player_id", maintain_order=True):
        pid = pid[0] if isinstance(pid, tuple) else pid
        rows = grp.to_dicts()
        if len(rows) < min_games:
            continue

        log = _log_rows(rows, ctx)

        rates: dict = {}
        for m, (col, bar) in MARKET_VALUE.items():
            vals = [float(r[col] or 0) for r in rows]
            if not any(vals):
                continue          # he doesn't play this market at all
            block = {}
            for wname, n in WINDOWS.items():
                tail = vals[-n:]
                if tail:
                    block[wname] = [sum(1 for v in tail if v >= bar), len(tail)]
            # per-season, so "'24-'25 vs '25-'26" reads like the reference
            for s in seasons:
                sv = [float(r[col] or 0) for r in rows if int(r["season"]) == s]
                if sv:
                    block[str(s)] = [sum(1 for v in sv if v >= bar), len(sv)]
            rates[m] = block

        out[pid] = {"log": log, "rates": rates, **({"post": post[pid]} if post.get(pid) else {})}
    return out


def write(logs: dict, out_dir: Path, prefix: str) -> Path | None:
    """{prefix}logs.json, or nothing at all when there are none: a failed read is not "nobody has played", and the published file stays (2026-12-28)."""
    if not logs:
        print(f"  {prefix}logs.json NOT written: no game logs this run, the published file stays")
        return None
    path = Path(out_dir) / f"{prefix}logs.json"
    path.write_text(json.dumps({"bars": MARKET_VALUE, "logs": logs}, separators=(",", ":")))
    return path


if __name__ == "__main__":
    g = build([2024, 2025])
    print(f"{len(g)} players with logs")
    wk = nfl.load_player_stats(seasons=[2025], summary_level="week")
    who = wk.filter(pl.col("player_display_name") == "Bijan Robinson")["player_id"].to_list()
    if who:
        b = g[who[0]]
        print("games:", len(b["log"]))
        print("TD rates:", b["rates"]["TD"])
        print("REC_YDS rates:", b["rates"]["REC_YDS"])
        print("last 3 games:", json.dumps(b["log"][-3:])[:300])
