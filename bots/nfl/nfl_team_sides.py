#!/usr/bin/env python3
"""nfl_team_sides.py -- what each club's OFFENSE does, and the same numbers for what its DEFENSE allows.

Written by nfl_bot.py as the `team_sides` block of nfl_matchup_extra.json (public football facts; that file ships plain). It reads the play-by-play
frame the build already holds (nfl_field._pbp) and the weekly player stats for positions (nfl_dvp._weekly), so it costs no extra download.

ONE SUM, READ TWICE. Every play is added up once, into one row per (game, club with the ball, club defending). The offense is those rows read by the
club with the ball; the defense is the same rows read by the club across from it. So the two sides cannot disagree.

WINDOWS are each club's OWN last 10 / 5 / 3 games, not the last 10 / 5 / 3 weeks (a bye never shortens one). `g` is the games really in the window: a
club with four games shows g = 4 under l5. Regular season only.

WHAT COUNTS
  Two-point tries are never a carry, a target, a throw or a play. Their points do count for the drive.
  car       every carry with a runner's name, kneel-downs and scrambles included (the league's own count)
  left / middle / right, and the six gaps: carries with a charted direction. Kneel-downs have none, so the three add up to less than car.
  *_10      runs of 10 or more yards; run10_pct is per carry
  tgt       throws with a named receiver; rec, recyd, yac on the caught ones; adot = air yards per target
  att       throws (no sacks); pass20 = caught for 20 or more yards; pass20_pct is per throw
  plays     runs and passes (no kneel-downs, no spikes); dropbacks = the passes, sacks included; a scramble is a run. pass_rate = dropbacks / plays,
            the rule nfl_tendencies.py uses
  third     third downs that ended in a first down or did not, as the play-by-play marks them; one wiped out by a penalty is not a try
  drives    possessions with at least one run, pass, punt or field goal try. Kneel-downs only, or a kick return only, is not a drive.
  pts       points the offense scored on them: 6 a touchdown, the try after it, 3 a field goal. Return and defensive scores are nobody's drive.
  rz_trips  drives with a snap at the opponent's 20 or closer, once a drive; rz_trip_td = the ones that ended in an offensive touchdown.
            A long touchdown from outside the 20 is not a trip.
  rb / wr / te / qb / oth   carries, targets, catches, yards and touchdowns by the man's position (fullbacks are backs; oth = anyone else, and a
            man with no position). The five add up to the club's total.
"""
from __future__ import annotations

from typing import Any

import polars as pl

WINDOWS = {"season": None, "l10": 10, "l5": 5, "l3": 3}
GROUPS = ("rb", "wr", "te", "qb", "oth")
GROUP_OF = {"RB": "rb", "FB": "rb", "HB": "rb", "WR": "wr", "TE": "te", "QB": "qb"}
GAPS = ("end", "tackle", "guard")
DIRECTIONS = ("left", "middle", "right")
LONG_RUN, LONG_PASS, RED_ZONE = 10, 20, 20
KEY = ["game_id", "week", "posteam", "defteam"]

# rate -> (top, bottom, times). Worked out from the window's own sums, never an average of averages.
RATES = {
    "ypc": ("ruyd", "car", 1), "run10_pct": ("run10", "car", 100),
    "ypr": ("recyd", "rec", 1), "yac_rec": ("yac", "rec", 1), "adot": ("air", "tgt", 1), "pass20_pct": ("pass20", "att", 100),
    "pass_rate": ("dropbacks", "plays", 100), "third_pct": ("third_conv", "third", 100),
    "pts_drive": ("pts", "drives", 1), "rz_td_pct": ("rz_trip_td", "rz_trips", 100),
}
COLUMNS = (
    ["g", "car", "ruyd", "ypc", "run10", "run10_pct", "rutd", "rz_car"]
    + [f"{d}_{s}" for d in DIRECTIONS for s in ("car", "yds", "10")]
    + [f"{d}_{gap}_{s}" for d in ("left", "right") for gap in GAPS for s in ("car", "yds", "10")]
    + ["att", "tgt", "rec", "recyd", "ypr", "yac", "yac_rec", "air", "adot", "pass20", "pass20_pct", "rectd", "rz_tgt",
       "plays", "dropbacks", "pass_rate", "sacks", "ints",
       "third", "third_conv", "third_pct", "drives", "pts", "pts_drive", "rz_trips", "rz_trip_td", "rz_td_pct"]
    + [f"{g}_{s}" for g in GROUPS for s in ("car", "ruyd", "rutd", "tgt", "rec", "recyd", "rectd")]
)


def _is(col: str) -> pl.Expr:
    return pl.col(col).fill_null(0) == 1


def _plays(p: pl.DataFrame, positions: dict[str, str]) -> pl.DataFrame:
    """Counts per (game, offense, defense) that need one play at a time."""
    ids = pl.DataFrame({"pid": list(positions), "grp": [GROUP_OF.get(v or "", "oth") for v in positions.values()]},
                       schema={"pid": pl.String, "grp": pl.String})
    d = p.filter(~_is("two_point_attempt"))
    for who, name in (("rusher_player_id", "run_grp"), ("receiver_player_id", "rec_grp")):
        d = d.join(ids.rename({"pid": who, "grp": name}), on=who, how="left").with_columns(pl.col(name).fill_null("oth"))

    yds, kind = pl.col("yards_gained").fill_null(0), pl.col("play_type")
    car = _is("rush_attempt") & pl.col("rusher_player_id").is_not_null()
    tgt = _is("pass_attempt") & pl.col("receiver_player_id").is_not_null()
    rec = tgt & _is("complete_pass")
    red = pl.col("yardline_100") <= RED_ZONE
    snap = pl.col("down").is_not_null() & kind.is_in(["run", "pass"])

    def n(when: pl.Expr) -> pl.Expr:
        return when.fill_null(False).sum()

    def total(value: pl.Expr, when: pl.Expr) -> pl.Expr:
        return pl.when(when.fill_null(False)).then(value).otherwise(0).sum()

    out = {
        "car": n(car), "ruyd": total(yds, car), "run10": n(car & (yds >= LONG_RUN)), "rutd": n(car & _is("rush_touchdown")), "rz_car": n(car & red),
        "att": n(_is("pass_attempt") & ~_is("sack")), "tgt": n(tgt), "rec": n(rec), "recyd": total(yds, rec),
        "yac": total(pl.col("yards_after_catch").fill_null(0), rec), "air": total(pl.col("air_yards").fill_null(0), tgt),
        "pass20": n(rec & (yds >= LONG_PASS)), "rectd": n(rec & _is("pass_touchdown")), "rz_tgt": n(tgt & red),
        "plays": n(snap), "dropbacks": n(snap & (kind == "pass")), "sacks": n(_is("sack")), "ints": n(_is("interception")),
        "third": n(_is("third_down_converted") | _is("third_down_failed")), "third_conv": n(_is("third_down_converted")),
    }
    lanes = {side: pl.col("run_location") == side for side in DIRECTIONS}
    lanes |= {f"{side}_{gap}": lanes[side] & (pl.col("run_gap") == gap) for side in ("left", "right") for gap in GAPS}
    for lane, here in lanes.items():
        out |= {f"{lane}_car": n(car & here), f"{lane}_yds": total(yds, car & here), f"{lane}_10": n(car & here & (yds >= LONG_RUN))}
    for g in GROUPS:
        runs, throws = car & (pl.col("run_grp") == g), pl.col("rec_grp") == g
        out |= {f"{g}_car": n(runs), f"{g}_ruyd": total(yds, runs), f"{g}_rutd": n(runs & _is("rush_touchdown")),
                f"{g}_tgt": n(tgt & throws), f"{g}_rec": n(rec & throws), f"{g}_recyd": total(yds, rec & throws),
                f"{g}_rectd": n(rec & throws & _is("pass_touchdown"))}
    return d.group_by(KEY).agg([e.cast(pl.Int64).alias(k) for k, e in out.items()])


def _drives(p: pl.DataFrame) -> pl.DataFrame:
    """Drives, their points and the red-zone trips per (game, offense, defense)."""
    kind, two = pl.col("play_type"), _is("two_point_attempt")
    snap = kind.is_in(["run", "pass", "punt", "field_goal"]) & pl.col("down").is_not_null() & ~two
    touchdown = snap & kind.is_in(["run", "pass"]) & _is("touchdown") & (pl.col("td_team") == pl.col("posteam"))
    d = (p.filter(pl.col("fixed_drive").is_not_null()).group_by([*KEY, "fixed_drive"]).agg(
            snap.fill_null(False).any().alias("real"),
            (snap & (pl.col("yardline_100") <= RED_ZONE)).fill_null(False).any().alias("trip"),
            touchdown.fill_null(False).any().alias("td"),
            (pl.col("extra_point_result") == "good").fill_null(False).sum().cast(pl.Int64).alias("xp"),
            (two & (pl.col("two_point_conv_result") == "success")).fill_null(False).sum().cast(pl.Int64).alias("two"),
            (pl.col("field_goal_result") == "made").fill_null(False).sum().cast(pl.Int64).alias("fg"))
          .filter(pl.col("real"))
          .with_columns((pl.when(pl.col("td")).then(6 + pl.col("xp") + 2 * pl.col("two")).otherwise(0) + 3 * pl.col("fg")).alias("pts")))
    return d.group_by(KEY).agg(
        pl.len().cast(pl.Int64).alias("drives"), pl.col("pts").sum().cast(pl.Int64), pl.col("trip").sum().cast(pl.Int64).alias("rz_trips"),
        (pl.col("trip") & pl.col("td")).sum().cast(pl.Int64).alias("rz_trip_td"))


def by_game(plays: pl.DataFrame, positions: dict[str, str]) -> pl.DataFrame:
    """One row per (game, club with the ball, club defending): every count, no rates."""
    p = plays.filter(pl.col("season_type") == "REG", pl.col("posteam").is_not_null(), pl.col("defteam").is_not_null())
    if p.is_empty():
        return pl.DataFrame()
    d = _plays(p, positions).join(_drives(p), on=KEY, how="left")
    return d.with_columns([pl.col(c).fill_null(0) for c in ("drives", "pts", "rz_trips", "rz_trip_td")])


def _side(games: pl.DataFrame, club: str) -> dict[str, dict[str, list]]:
    """{club: {window: [one value per COLUMNS entry]}}, reading the game rows by `club` (posteam = offense, defteam = defense)."""
    sums = [c for c in games.columns if c not in KEY]
    out: dict[str, dict[str, list]] = {}
    for (team,), rows in games.sort(["week", "game_id"], descending=True).group_by([club], maintain_order=True):
        for name, size in WINDOWS.items():
            cut = rows if size is None else rows.head(size)
            cell: dict[str, Any] = {"g": cut.height, **cut.select(pl.col(sums).sum()).row(0, named=True)}
            for rate, (top, bottom, times) in RATES.items():
                cell[rate] = round(times * cell[top] / cell[bottom], 1 if times == 100 else 2) if cell[bottom] else None
            out.setdefault(team, {})[name] = [cell[c] for c in COLUMNS]
    return {t: out[t] for t in sorted(out)}


def build_from(plays: pl.DataFrame, positions: dict[str, str], season: int) -> dict[str, Any]:
    """The block, or {} when there is no regular-season play yet."""
    games = by_game(plays, positions)
    if games.is_empty():
        return {}
    return {"season": int(season), "through_week": int(games["week"].max()), "windows": list(WINDOWS), "columns": list(COLUMNS),
            "offense": _side(games, "posteam"), "defense": _side(games, "defteam")}


def build(season: int) -> dict[str, Any]:
    import nfl_dvp
    import nfl_field
    men = nfl_dvp._weekly(season).sort("week").group_by("player_id", maintain_order=True).agg(pl.col("position").drop_nulls().last())
    return build_from(nfl_field._pbp(season), dict(men.iter_rows()), season)


def cell(block: dict[str, Any], side: str, club: str, window: str = "season") -> dict[str, Any]:
    """One club's window as {column: value}: how a reader opens the arrays."""
    return dict(zip(block["columns"], block[side][club][window]))
