#!/usr/bin/env python3
"""nfl_team_sides.py -- what each club's OFFENSE does, and the same numbers for what its DEFENSE allows.

Written by nfl_bot.py as the `team_sides` block of nfl_matchup_extra.json (public football facts; that file ships plain). It reads the play-by-play
frame the build already holds, the weekly player stats for positions (nfl_dvp._weekly) and this season's charting (the file
nfl_tendencies.py reads), so it costs no extra download.

ONE SUM, READ TWICE. Every play is added up once, into one row per (game, club with the ball, club defending). The offense is those rows read by the
club with the ball; the defense is the same rows read by the club across from it. So the two sides cannot disagree.

WINDOWS are each club's OWN last 10 / 5 / 3 games, not the last 10 / 5 / 3 weeks (a bye never shortens one). `g` is the games really in the window: a
club with four games shows g = 4 under l5. Regular season only.

THE PLAYOFFS, KEPT APART: once a playoff game is in, `playoffs` holds the same columns for those games alone (Weeks 19 to 22), one row a club, and no
window above ever counts them. Absent = none played.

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

AGAINST THE BLITZ AND BY THE BOX (2026-12-29). Charted by hand and out a day or two after the game, so these run a little behind the rest:
`counted_to` is the last week with charting, chart_g the games of the window that have it, and every count below is out of charted plays only.
  blz / nob     dropbacks with five or more rushers / with four or fewer. A dropback is a throw, a sack or a scramble. blz_pct = blz of the two: for a
                defense, how often it blitzes; for an offense, how often it is blitzed.
  box8 / box7 / box6   runs with eight or more defenders in the box / seven / six or fewer. A scramble is not one: nobody called it. box8_pct = box8 of
                the three. (nfl_tendencies.py files a scramble as a run, so its blitz and box rates sit within a point or two of these.)
  *_n, *_yds, *_td, *_succ   plays, yards, touchdowns by the offense, and plays that raised its expected points (the play-by-play's `success`)
  *_ypp, *_succ_pct          yards a play, success rate
There is no "was he pressured" column: this season's charting does not carry one.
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
BLITZ, HEAVY_BOX, LIGHT_BOX, MOST = 5, 8, 6, 11             # over eleven men is a typing slip in the charting (2026 has two): not counted
LOOKS = ("blz", "nob", "box8", "box7", "box6")
KEY = ["game_id", "week", "posteam", "defteam"]
NO_CHARTING = pl.DataFrame(schema={"game_id": pl.String, "play_id": pl.Float64, "rushers": pl.Int64, "box": pl.Int64})

# rate -> (top, bottom, times). Worked out from the window's own sums, never an average of averages.
RATES = {
    "ypc": ("ruyd", "car", 1), "run10_pct": ("run10", "car", 100),
    "ypr": ("recyd", "rec", 1), "yac_rec": ("yac", "rec", 1), "adot": ("air", "tgt", 1), "pass20_pct": ("pass20", "att", 100),
    "pass_rate": ("dropbacks", "plays", 100), "third_pct": ("third_conv", "third", 100),
    "pts_drive": ("pts", "drives", 1), "rz_td_pct": ("rz_trip_td", "rz_trips", 100),
    "blz_pct": ("blz_n", "blz_of", 100), "box8_pct": ("box8_n", "box_of", 100),
    **{f"{k}_ypp": (f"{k}_yds", f"{k}_n", 1) for k in LOOKS}, **{f"{k}_succ_pct": (f"{k}_succ", f"{k}_n", 100) for k in LOOKS},
}
COLUMNS = (
    ["g", "car", "ruyd", "ypc", "run10", "run10_pct", "rutd", "rz_car"]
    + [f"{d}_{s}" for d in DIRECTIONS for s in ("car", "yds", "10")]
    + [f"{d}_{gap}_{s}" for d in ("left", "right") for gap in GAPS for s in ("car", "yds", "10")]
    + ["att", "tgt", "rec", "recyd", "ypr", "yac", "yac_rec", "air", "adot", "pass20", "pass20_pct", "rectd", "rz_tgt",
       "plays", "dropbacks", "pass_rate", "sacks", "ints",
       "third", "third_conv", "third_pct", "drives", "pts", "pts_drive", "rz_trips", "rz_trip_td", "rz_td_pct"]
    + [f"{g}_{s}" for g in GROUPS for s in ("car", "ruyd", "rutd", "tgt", "rec", "recyd", "rectd")]
    + ["chart_g", "blz_of", "blz_pct", "box_of", "box8_pct"]
    + [f"{k}_{s}" for k in LOOKS for s in ("n", "yds", "ypp", "succ", "succ_pct", "td")]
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


def _looks(p: pl.DataFrame, charting: pl.DataFrame) -> pl.DataFrame:
    """The blitz and box counts per (game, offense, defense). A play with no charting, or a 0 (uncharted), is in none of them."""
    snap = pl.col("play_type").is_in(["run", "pass"]) & ~_is("two_point_attempt")
    drop = _is("qb_dropback")
    d = p.filter(snap).with_columns(pl.col("play_id").cast(pl.Float64)).join(charting, on=["game_id", "play_id"], how="inner")
    rush, box = pl.col("rushers"), pl.col("box")
    passes, runs = drop & rush.is_between(1, MOST), ~drop & box.is_between(1, MOST)
    when = {"blz": passes & (rush >= BLITZ), "nob": passes & (rush < BLITZ),
            "box8": runs & (box >= HEAVY_BOX), "box7": runs & box.is_between(LIGHT_BOX + 1, HEAVY_BOX - 1), "box6": runs & (box <= LIGHT_BOX)}
    out = {"chart_g": pl.len().clip(0, 1), "blz_of": passes.fill_null(False).sum(), "box_of": runs.fill_null(False).sum()}
    for k, w in when.items():
        w = w.fill_null(False)
        out |= {f"{k}_n": w.sum(), f"{k}_yds": pl.when(w).then(pl.col("yards_gained").fill_null(0)).otherwise(0).sum(),
                f"{k}_succ": (w & _is("success")).sum(), f"{k}_td": (w & _is("touchdown") & (pl.col("td_team") == pl.col("posteam"))).fill_null(False).sum()}
    return d.group_by(KEY).agg([e.cast(pl.Int64).alias(k) for k, e in out.items()])


def by_game(plays: pl.DataFrame, positions: dict[str, str], charting: pl.DataFrame, season_type: str = "REG") -> pl.DataFrame:
    """One row per (game, club with the ball, club defending): every count, no rates."""
    p = plays.filter(pl.col("season_type") == season_type, pl.col("posteam").is_not_null(), pl.col("defteam").is_not_null())
    if p.is_empty():
        return pl.DataFrame()
    d = _plays(p, positions).join(_drives(p), on=KEY, how="left").join(_looks(p, charting), on=KEY, how="left")
    return d.with_columns(pl.col(pl.Int64).fill_null(0))


def _side(games: pl.DataFrame, club: str, windows: dict[str, int | None] = WINDOWS) -> dict[str, dict[str, list]]:
    """{club: {window: [one value per COLUMNS entry]}}, reading the game rows by `club` (posteam = offense, defteam = defense)."""
    sums = [c for c in games.columns if c not in KEY]
    out: dict[str, dict[str, list]] = {}
    for (team,), rows in games.sort(["week", "game_id"], descending=True).group_by([club], maintain_order=True):
        for name, size in windows.items():
            cut = rows if size is None else rows.head(size)
            cell: dict[str, Any] = {"g": cut.height, **cut.select(pl.col(sums).sum()).row(0, named=True)}
            for rate, (top, bottom, times) in RATES.items():
                cell[rate] = round(times * cell[top] / cell[bottom], 1 if times == 100 else 2) if cell[bottom] else None
            out.setdefault(team, {})[name] = [cell[c] for c in COLUMNS]
    return {t: out[t] for t in sorted(out)}


def _charted_to(games: pl.DataFrame) -> int | None:
    weeks = games.filter(pl.col("chart_g") > 0)["week"]
    return int(weeks.max()) if len(weeks) else None


def build_from(plays: pl.DataFrame, positions: dict[str, str], season: int, charting: pl.DataFrame = NO_CHARTING) -> dict[str, Any]:
    """The block, or {} when there is no regular-season play yet."""
    games = by_game(plays, positions, charting)
    if games.is_empty():
        return {}
    block = {"season": int(season), "through_week": int(games["week"].max()), "counted_to": _charted_to(games), "windows": list(WINDOWS),
             "columns": list(COLUMNS), "offense": _side(games, "posteam"), "defense": _side(games, "defteam")}
    post = by_game(plays, positions, charting, "POST")
    if not post.is_empty():
        one = {side: {t: w["all"] for t, w in _side(post, club, {"all": None}).items()} for side, club in (("offense", "posteam"), ("defense", "defteam"))}
        block["playoffs"] = {"through_week": int(post["week"].max()), "counted_to": _charted_to(post), **one}
    return block


def _charting(season: int) -> pl.DataFrame:
    """Rushers and men in the box per play. None yet, or unreadable = no counts (chart_g 0, every rate empty), and the rest of the block still goes out."""
    import nflreadpy as nfl
    try:
        f = nfl.load_ftn_charting(seasons=[season])
    except Exception as exc:
        print(f"  team sides: no {season} charting ({type(exc).__name__}: {exc})")
        return NO_CHARTING
    if f.is_empty():
        return NO_CHARTING
    return f.select(pl.col("nflverse_game_id").cast(pl.String).alias("game_id"), pl.col("nflverse_play_id").cast(pl.Float64).alias("play_id"),
                    pl.col("n_pass_rushers").cast(pl.Int64, strict=False).alias("rushers"),
                    pl.col("n_defense_box").cast(pl.Int64, strict=False).alias("box")).unique(subset=["game_id", "play_id"], keep="first")


def build(season: int) -> dict[str, Any]:
    import nflreadpy as nfl
    import nfl_dvp
    men = nfl_dvp._weekly(season).sort("week").group_by("player_id", maintain_order=True).agg(pl.col("position").drop_nulls().last())
    return build_from(nfl.load_pbp(seasons=[season]), dict(men.iter_rows()), season, _charting(season))


def cell(block: dict[str, Any], side: str, club: str, window: str = "season") -> dict[str, Any]:
    """One club's window as {column: value}: how a reader opens the arrays."""
    return dict(zip(block["columns"], block[side][club][window]))
