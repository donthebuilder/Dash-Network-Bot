#!/usr/bin/env python3
"""nfl_zones.py — work inside the 20, the 10 and the 5, game by game.

Donovan, 2026-12-13 (notebook): "Red zone snap %, GL snap %, touch percentage in those areas", and "RZ target avg a game in
splits, game by game, needs more depth". Then, on the snap half: we don't need 2025 stats.

WHAT THIS IS. For every player-game: his targets and carries with the ball inside the opponent's 20 (rz), 10 (i10) and 5 (i5),
and his SHARE of his club's chances there that game (targets + carries; a chance is a play called to him, caught or not).
A share is the number that travels between a blowout and a one-score game; the raw count moves with game script.

WHAT THIS IS NOT. Snap % by field zone (who was on the field each play) needs nflverse's participation file, which is
published once a year after the postseason (nfl_charting.py has the history). There is none for the live season, and Donovan
does not want last season's, so there is no zone snap % here. The game-level snap % (nfl_snaps.py) is a different file and
says nothing about where on the field the snaps were.

Same play filter as nfl_explosive.team_usage: a target is a pass attempt with a named receiver, a carry a rush attempt with a
named rusher, regular season only. Two-point tries are plays from the 2 and count, as they do there.
"""
from __future__ import annotations
import functools

import nflreadpy as nfl
import polars as pl

ZONES = {"rz": 20, "i10": 10, "i5": 5}


@functools.lru_cache(maxsize=4)
def _plays(season: int) -> pl.DataFrame:
    """One row per target or carry inside the 20: player_id, team, week, yl, kind ('tgt' | 'car')."""
    p = (nfl.load_pbp(seasons=[season])
           .filter(pl.col("season_type") == "REG", pl.col("yardline_100") <= 20))
    tgt = (p.filter(pl.col("pass_attempt") == 1, pl.col("receiver_player_id").is_not_null())
            .select(pl.col("receiver_player_id").alias("player_id"), pl.col("posteam").alias("team"), "week",
                    pl.col("yardline_100").alias("yl"), pl.lit("tgt").alias("kind")))
    car = (p.filter(pl.col("rush_attempt") == 1, pl.col("rusher_player_id").is_not_null())
            .select(pl.col("rusher_player_id").alias("player_id"), pl.col("posteam").alias("team"), "week",
                    pl.col("yardline_100").alias("yl"), pl.lit("car").alias("kind")))
    return pl.concat([tgt, car]).filter(pl.col("team").is_not_null())


def _share(n: pl.Expr, tot: pl.Expr) -> pl.Expr:
    return pl.when(tot > 0).then((100 * n / tot).round(1)).otherwise(None)


def player_games(season: int) -> pl.DataFrame:
    """player_id, team, week, and per zone z: {z}_tgt, {z}_car, {z}_team (the club's chances there that game), {z}_sh (%)."""
    d = _plays(season)
    key = ["player_id", "team", "week"]
    out = d.select(key).unique()
    for z, yl in ZONES.items():
        dz = d.filter(pl.col("yl") <= yl)
        mine = dz.group_by(key).agg((pl.col("kind") == "tgt").sum().alias(f"{z}_tgt"),
                                    (pl.col("kind") == "car").sum().alias(f"{z}_car"))
        team = dz.group_by(["team", "week"]).agg(pl.len().alias(f"{z}_team"))
        out = (out.join(mine, on=key, how="left").join(team, on=["team", "week"], how="left")
                  .with_columns(pl.col(f"{z}_tgt").fill_null(0), pl.col(f"{z}_car").fill_null(0), pl.col(f"{z}_team").fill_null(0)))
        out = out.with_columns(_share(pl.col(f"{z}_tgt") + pl.col(f"{z}_car"), pl.col(f"{z}_team")).alias(f"{z}_sh"))
    return out


def team_games(season: int) -> pl.DataFrame:
    """team, week, and per zone the club's chances there: {z}_team. A club with a game but no trip inside the 20 is absent."""
    d = _plays(season)
    out = d.select(["team", "week"]).unique()
    for z, yl in ZONES.items():
        out = out.join(d.filter(pl.col("yl") <= yl).group_by(["team", "week"]).agg(pl.len().alias(f"{z}_team")),
                       on=["team", "week"], how="left").with_columns(pl.col(f"{z}_team").fill_null(0))
    return out


def season_usage(season: int) -> dict:
    """{team: {player_id: {f"{z}_tgt", f"{z}_car", f"{z}_opp", f"{z}_sh" (% of the club's chances there this season)}}}."""
    d = _plays(season)
    out: dict = {}
    for z, yl in ZONES.items():
        dz = d.filter(pl.col("yl") <= yl)
        tot = {r["team"]: int(r["n"]) for r in dz.group_by("team").agg(pl.len().alias("n")).iter_rows(named=True)}
        g = dz.group_by(["team", "player_id"]).agg((pl.col("kind") == "tgt").sum().alias("tgt"),
                                                   (pl.col("kind") == "car").sum().alias("car"))
        for r in g.iter_rows(named=True):
            opp = int(r["tgt"]) + int(r["car"])
            cell = out.setdefault(r["team"], {}).setdefault(r["player_id"], {})
            cell[f"{z}_tgt"], cell[f"{z}_car"], cell[f"{z}_opp"] = int(r["tgt"]), int(r["car"]), opp
            cell[f"{z}_sh"] = round(100 * opp / tot[r["team"]], 1) if tot.get(r["team"]) else None
    return out


if __name__ == "__main__":
    import sys
    s = int(sys.argv[1]) if len(sys.argv) > 1 else 2025
    g = player_games(s)
    print(f"{s}: {g.height} player-games with a chance inside the 20")
    print(g.sort("i5_team", descending=True).head(5))
    u = season_usage(s)
    top = sorted(((t, p, c) for t, v in u.items() for p, c in v.items() if c.get("i5_opp")), key=lambda x: -x[2]["i5_opp"])[:5]
    for t, p, c in top:
        print(t, p, c)
