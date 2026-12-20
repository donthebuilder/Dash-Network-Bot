#!/usr/bin/env python3
"""nfl_dvp.py — Defense vs Position, BY DEPTH ROLE.

The distinction that makes this worth building: "what this defense allows to
wide receivers" is close to useless, because it averages a WR1 and a fourth
receiver into one number. What a bettor needs is what it allows to the guy in
the ROLE his player occupies — WR1, WR2, WR3, TE1, TE2, RB1, RB2, QB.

HOW ROLE IS ASSIGNED, and why it isn't circular. The obvious approach — rank a
team's receivers by targets IN that game — is backwards: a true WR1 who gets
blanketed and sees two targets would be scored as a WR3, so a defense would get
credit for shutting down a WR3 it actually shut down a WR1. Role has to be the
role he carried INTO the game, so it's assigned off trailing usage only
(target share for pass catchers, carry share for backs), with season-to-date as
the fallback in the early weeks when no trailing window exists.

Every cell also carries its LEAGUE RANK, because 66 receiving yards allowed
means nothing until you know it's 6th-most in the league. Rank 1 = most
allowed, i.e. the softest matchup, which is the direction a bettor reads.

Windows: full season, plus last 3 / 5 / 10 games, since a defense in week 12 is
often not the defense that played week 2.
"""
from __future__ import annotations
import functools

import nflreadpy as nfl
import polars as pl

# role -> (position group, depth index). Depth is 1-based.
PASS_ROLES = [("WR", 3), ("TE", 2)]     # WR1-3, TE1-2
RUSH_ROLES = [("RB", 2)]                # RB1-2

WINDOWS = {"season": None, "l3": 3, "l5": 5, "l10": 10}

# The columns the reference view shows, in order.
DVP_STATS = ["td", "rectd", "rshtd", "rec_g", "recyd_g", "rsha_g", "rshyd_g", "rz_tgts", "rz_car",
             "rec20", "deep_rec", "rsh20"]   # 2026-12-20 (Donovan): 20+ yard catches, deep (20+ air yard) catches, 20+ yard runs allowed

# Which stats actually mean something for a given role.
_RECEIVING = {"td", "rectd", "rec_g", "recyd_g", "rz_tgts", "rec20", "deep_rec"}
_RUSHING = {"td", "rshtd", "rsha_g", "rshyd_g", "rz_car", "rsh20"}


def STATS_FOR_ROLE(role: str) -> set[str]:
    r = str(role or "")
    if r.startswith("QB"):
        return _RUSHING                      # QB rushing line only
    if r.startswith("RB") or "RB" in r:
        return _RECEIVING | _RUSHING         # backs do both
    return _RECEIVING                        # WR / TE


@functools.lru_cache(maxsize=4)
def _pbp(season: int) -> pl.DataFrame:
    return nfl.load_pbp(seasons=[season]).filter(pl.col("season_type") == "REG")


@functools.lru_cache(maxsize=4)
def _weekly(season: int) -> pl.DataFrame:
    return (nfl.load_player_stats(seasons=[season], summary_level="week")
              .filter(pl.col("season_type") == "REG"))


def depth_roles(season: int) -> pl.DataFrame:
    """Per player-week: the depth role he carried INTO that game.

    Trailing usage only — never the current week — so a shut-down WR1 is still
    scored as a WR1 rather than being demoted by the very outcome we're
    measuring.
    """
    wk = _weekly(season).select(
        ["player_id", "player_display_name", "position", "team", "week",
         "targets", "carries"]).with_columns(
        pl.col("targets").fill_null(0), pl.col("carries").fill_null(0))

    weeks = sorted(wk["week"].unique().to_list())
    out = []
    for w in weeks:
        hist = wk.filter(pl.col("week") < w)
        if hist.height == 0:
            # Week 1 has no history at all. Everyone is unranked rather than
            # guessed at; the row simply carries no role.
            continue
        # TRADES (2026-11-19, Donovan: "we gotta be more updated on when there are trades"). A man is ranked inside the club he is
        # on NOW -- his newest club through this week (this week's row says only which club, never how he did) -- on his trailing
        # usage from EVERY club. Before, usage was keyed on (player, club): a traded man had no role in his first game for the new
        # club (his touchdowns fell out of the role rows) and a thin one after, while his old club kept him in its depth order.
        # A man with no earlier game anywhere (a debut) ranks on 0 and lands in the deep bucket instead of dropping out.
        seen = wk.filter(pl.col("week") <= w).sort(["player_id", "week"])
        now = seen.group_by("player_id").agg(pl.col("team").last(), pl.col("position").last())
        usage = now.join(
            hist.group_by("player_id").agg(
                pl.col("targets").sum().alias("tgt"),
                pl.col("carries").sum().alias("car"),
                pl.len().alias("gp")),
            on="player_id", how="left").with_columns(
            pl.col("tgt").fill_null(0), pl.col("car").fill_null(0), pl.col("gp").fill_null(0))

        parts = []
        # A FIXED ORDER ON A TIE (2026-11-19): rank("ordinal") breaks ties by row order, and a group_by's row
        # order changes run to run -- measured: 54-76 of 4,338 player-weeks changed role between four runs on
        # the same data (HOU's WR2 TDs read 5, 5, 6, 5). Ties now go to more games, then the lower player id.
        for pos, depth in PASS_ROLES:
            r = (usage.filter(pl.col("position") == pos)
                      .sort(["team", "tgt", "gp", "player_id"], descending=[False, True, True, False])
                      .with_columns(pl.int_range(1, pl.len() + 1).over("team").alias("rk")))
            parts.append(r.with_columns(
                pl.when(pl.col("rk") <= depth)
                  .then(pl.format("{}{}", pl.lit(pos), pl.col("rk")))
                  .otherwise(pl.format("Other {}", pl.lit(pos))).alias("role")))
        for pos, depth in RUSH_ROLES:
            r = (usage.filter(pl.col("position") == pos)
                      .sort(["team", "car", "gp", "player_id"], descending=[False, True, True, False])
                      .with_columns(pl.int_range(1, pl.len() + 1).over("team").alias("rk")))
            parts.append(r.with_columns(
                pl.when(pl.col("rk") <= depth)
                  .then(pl.format("{}{}", pl.lit(pos), pl.col("rk")))
                  .otherwise(pl.format("Other {}", pl.lit(pos))).alias("role")))
        qb = usage.filter(pl.col("position") == "QB").with_columns(pl.lit("QB").alias("role"))
        parts.append(qb)

        roles = pl.concat([p.select(["player_id", "team", "role"]) for p in parts])
        out.append(roles.with_columns(pl.lit(w).cast(pl.Int32).alias("week")))

    return pl.concat(out) if out else wk.head(0).select(["player_id", "team", "week"])


def _explosive(season: int) -> pl.DataFrame:
    """Per player-week: 20+ yard catches, deep (20+ air yard) catches and 20+ yard runs, from the play-by-play.
    A catch is a completed pass; yards are the play's yards_gained; air_yards is how far it travelled past the line."""
    p = _pbp(season)
    rec = (p.filter(pl.col("pass_attempt") == 1, pl.col("complete_pass") == 1, pl.col("receiver_player_id").is_not_null())
            .group_by([pl.col("receiver_player_id").alias("player_id"), "week"])
            .agg((pl.col("yards_gained") >= 20).sum().alias("rec20"),
                 (pl.col("air_yards").fill_null(0) >= 20).sum().alias("deep_rec")))
    rsh = (p.filter(pl.col("rush_attempt") == 1, pl.col("rusher_player_id").is_not_null())
            .group_by([pl.col("rusher_player_id").alias("player_id"), "week"])
            .agg((pl.col("yards_gained") >= 20).sum().alias("rsh20")))
    return rec.join(rsh, on=["player_id", "week"], how="full", coalesce=True).with_columns(
        pl.col("rec20").fill_null(0), pl.col("deep_rec").fill_null(0), pl.col("rsh20").fill_null(0))


def _rz(season: int) -> pl.DataFrame:
    """Red-zone targets and carries per player-week."""
    p = _pbp(season).filter(pl.col("yardline_100") <= 20)
    tgt = (p.filter(pl.col("pass_attempt") == 1, pl.col("receiver_player_id").is_not_null())
            .group_by([pl.col("receiver_player_id").alias("player_id"), "week"])
            .agg(pl.len().alias("rz_tgts")))
    car = (p.filter(pl.col("rush_attempt") == 1, pl.col("rusher_player_id").is_not_null())
            .group_by([pl.col("rusher_player_id").alias("player_id"), "week"])
            .agg(pl.len().alias("rz_car")))
    return tgt.join(car, on=["player_id", "week"], how="full", coalesce=True).with_columns(
        pl.col("rz_tgts").fill_null(0), pl.col("rz_car").fill_null(0))


def build(season: int) -> dict:
    """{window: {defense_team: {role: {stat: value, stat_rank: n}}}}"""
    wk = _weekly(season).select(
        ["player_id", "position", "team", "opponent_team", "week",
         "receiving_tds", "rushing_tds", "receiving_yards", "rushing_yards",
         "receptions", "carries"])
    for c in ("receiving_tds", "rushing_tds", "receiving_yards", "rushing_yards", "receptions", "carries"):
        wk = wk.with_columns(pl.col(c).fill_null(0))

    wk = (wk.join(depth_roles(season), on=["player_id", "team", "week"], how="inner")
            .join(_rz(season), on=["player_id", "week"], how="left")
            .join(_explosive(season), on=["player_id", "week"], how="left")
            .with_columns(pl.col("rz_tgts").fill_null(0), pl.col("rz_car").fill_null(0),
                          pl.col("rec20").fill_null(0), pl.col("deep_rec").fill_null(0), pl.col("rsh20").fill_null(0)))

    max_week = int(wk["week"].max())
    out: dict = {}

    for wname, wlen in WINDOWS.items():
        sub = wk if wlen is None else wk.filter(pl.col("week") > max_week - wlen)
        if sub.height == 0:
            continue

        # games each defense played inside the window — the per-game denominator
        games = (sub.group_by("opponent_team")
                    .agg(pl.col("week").n_unique().alias("g"))
                    .rename({"opponent_team": "def_team"}))

        agg = (sub.group_by(["opponent_team", "role"]).agg(
                    (pl.col("receiving_tds") + pl.col("rushing_tds")).sum().alias("td"),
                    pl.col("receiving_tds").sum().alias("rectd"),
                    pl.col("rushing_tds").sum().alias("rshtd"),
                    pl.col("receiving_yards").sum().alias("recyd"),
                    pl.col("rushing_yards").sum().alias("rshyd"),
                    pl.col("receptions").sum().alias("rec"),
                    pl.col("carries").sum().alias("rsha"),
                    pl.col("rz_tgts").sum().alias("rz_tgts"),
                    pl.col("rz_car").sum().alias("rz_car"),
                    pl.col("rec20").sum().alias("rec20"),
                    pl.col("deep_rec").sum().alias("deep_rec"),
                    pl.col("rsh20").sum().alias("rsh20"))
                 .rename({"opponent_team": "def_team"})
                 .join(games, on="def_team", how="left")
                 .with_columns(
                     (pl.col("rec") / pl.col("g").clip(1)).round(1).alias("rec_g"),
                     (pl.col("rsha") / pl.col("g").clip(1)).round(1).alias("rsha_g"),
                     (pl.col("recyd") / pl.col("g").clip(1)).round(1).alias("recyd_g"),
                     (pl.col("rshyd") / pl.col("g").clip(1)).round(1).alias("rshyd_g")))

        # LEAGUE RANK per (role, stat). 1 = allows the most = softest matchup.
        for s in DVP_STATS:
            agg = agg.with_columns(
                pl.col(s).rank("min", descending=True).over("role").cast(pl.Int32).alias(f"{s}_rank"))

        blob: dict = {}
        for r in agg.iter_rows(named=True):
            cell = {}
            keep = STATS_FOR_ROLE(r["role"])
            for s in DVP_STATS:
                # N/A rather than a number, when the stat doesn't apply to the
                # role. A receiver has no rushing line and a quarterback has no
                # receiving line; printing 0.0 (or -0.6, off a trick play) for
                # those reads as a measurement instead of a category error.
                if s not in keep:
                    continue
                v = r.get(s)
                if v is None:
                    continue
                cell[s] = round(float(v), 1)
                cell[f"{s}_rank"] = int(r[f"{s}_rank"])
            cell["g"] = int(r.get("g") or 0)
            blob.setdefault(r["def_team"], {})[r["role"]] = cell
        out[wname] = blob

    return out


# td / rectd / rshtd / rz_tgts / rz_car (2026-11-19, Donovan: "total touchdowns, total receiving touchdowns, rushing
# touchdowns, red zone targets ... isn't showing up" on the Slate's Total row). Same units as the role cells in build():
# COUNTS over the window, not per game; the site's Total row fills a column only when the cell carries it.
TOTAL_STATS = ["td", "rectd", "rshtd", "rec_g", "recyd_g", "rsha_g", "rshyd_g", "rz_tgts", "rz_car", "yds_g",
               "rec20", "deep_rec", "rsh20", "xpl_pct", "xpl_off_pct"]


def _team_explosive(season: int) -> pl.DataFrame:
    """Per team-week from the play-by-play (2026-12-20, Donovan: explosive play percentage, offense and defense).
    EXPLOSIVE PLAY = a completed pass of 20+ yards or a run of 10+ yards (the usual definition); the percentage is explosive
    plays over every pass attempt and run. `def_*` is what the team's DEFENSE allowed, `off_*` what its OFFENSE produced.
    rec20 / deep_rec / rsh20 are allowed (20+ yard catches, 20+ air-yard catches, 20+ yard runs)."""
    p = _pbp(season).filter((pl.col("pass_attempt") == 1) | (pl.col("rush_attempt") == 1))
    comp = (pl.col("pass_attempt") == 1) & (pl.col("complete_pass") == 1)
    p = p.with_columns(
        ((comp & (pl.col("yards_gained") >= 20)) | ((pl.col("rush_attempt") == 1) & (pl.col("yards_gained") >= 10))).cast(pl.Int32).alias("xpl"),
        (comp & (pl.col("yards_gained") >= 20)).cast(pl.Int32).alias("r20"),
        (comp & (pl.col("air_yards").fill_null(0) >= 20)).cast(pl.Int32).alias("dp"),
        ((pl.col("rush_attempt") == 1) & (pl.col("yards_gained") >= 20)).cast(pl.Int32).alias("s20"))
    d = (p.filter(pl.col("defteam").is_not_null()).group_by(["defteam", "week"]).agg(
            pl.len().alias("def_plays"), pl.col("xpl").sum().alias("def_xpl"),
            pl.col("r20").sum().alias("rec20"), pl.col("dp").sum().alias("deep_rec"), pl.col("s20").sum().alias("rsh20"))
          .rename({"defteam": "team"}))
    o = (p.filter(pl.col("posteam").is_not_null()).group_by(["posteam", "week"]).agg(
            pl.len().alias("off_plays"), pl.col("xpl").sum().alias("off_xpl")).rename({"posteam": "team"}))
    return d.join(o, on=["team", "week"], how="full", coalesce=True)


def build_total(season: int) -> dict:
    """{window: {defense_team: {stat: value, stat_rank: n, g: games}}} -- the
    WHOLE defense, every player who caught or carried against it (no depth
    role, no role join), with the league rank. 1 = allows the most.

    rec_g / recyd_g / rsha_g / rshyd_g / yds_g are per game; td / rectd / rshtd /
    rz_tgts / rz_car are counts over the window, the same units the role cells use.
    td is receiving + rushing touchdowns by catchers and rushers (no return or
    defensive scores). yds_g is receiving + rushing yards: sack yards and QB
    scrambles lost are not netted, so it is the yards the pass catchers and
    rushers gained, not the NFL's official team total. Published under its own
    key (dvp_total), never as a pseudo-role inside dvp: several readers walk
    every role in a team's dvp blob and a team-wide row is not a role.
    """
    wk = _weekly(season).select(
        ["player_id", "opponent_team", "week", "receiving_tds", "rushing_tds",
         "receiving_yards", "rushing_yards", "receptions", "carries"])
    for c in ("receiving_tds", "rushing_tds", "receiving_yards", "rushing_yards", "receptions", "carries"):
        wk = wk.with_columns(pl.col(c).fill_null(0))
    wk = wk.filter(pl.col("opponent_team").is_not_null())
    if wk.height == 0:
        return {}
    wk = (wk.join(_rz(season), on=["player_id", "week"], how="left")
            .with_columns(pl.col("rz_tgts").fill_null(0), pl.col("rz_car").fill_null(0)))
    max_week = int(wk["week"].max())
    out: dict = {}
    for wname, wlen in WINDOWS.items():
        sub = wk if wlen is None else wk.filter(pl.col("week") > max_week - wlen)
        if sub.height == 0:
            continue
        agg = (sub.group_by("opponent_team").agg(
                    pl.col("week").n_unique().alias("g"),
                    (pl.col("receiving_tds") + pl.col("rushing_tds")).sum().alias("td"),
                    pl.col("receiving_tds").sum().alias("rectd"),
                    pl.col("rushing_tds").sum().alias("rshtd"),
                    pl.col("rz_tgts").sum().alias("rz_tgts"),
                    pl.col("rz_car").sum().alias("rz_car"),
                    pl.col("receptions").sum().alias("rec"),
                    pl.col("receiving_yards").sum().alias("recyd"),
                    pl.col("carries").sum().alias("rsha"),
                    pl.col("rushing_yards").sum().alias("rshyd"))
                 .with_columns(
                     (pl.col("rec") / pl.col("g").clip(1)).round(1).alias("rec_g"),
                     (pl.col("recyd") / pl.col("g").clip(1)).round(1).alias("recyd_g"),
                     (pl.col("rsha") / pl.col("g").clip(1)).round(1).alias("rsha_g"),
                     (pl.col("rshyd") / pl.col("g").clip(1)).round(1).alias("rshyd_g"))
                 .with_columns((pl.col("recyd_g") + pl.col("rshyd_g")).round(1).alias("yds_g")))
        te = _team_explosive(season)
        te = te.filter(pl.col("week") > max_week - wlen) if wlen is not None else te
        te = te.group_by("team").agg(
            pl.col("rec20").sum(), pl.col("deep_rec").sum(), pl.col("rsh20").sum(),
            (100 * pl.col("def_xpl").sum() / pl.col("def_plays").sum().clip(1)).round(1).alias("xpl_pct"),
            (100 * pl.col("off_xpl").sum() / pl.col("off_plays").sum().clip(1)).round(1).alias("xpl_off_pct"))
        agg = agg.join(te.rename({"team": "opponent_team"}), on="opponent_team", how="left").with_columns(
            [pl.col(c).fill_null(0) for c in ("rec20", "deep_rec", "rsh20", "xpl_pct", "xpl_off_pct")])
        for s in TOTAL_STATS:
            agg = agg.with_columns(pl.col(s).rank("min", descending=True).cast(pl.Int32).alias(f"{s}_rank"))
        blob: dict = {}
        for r in agg.iter_rows(named=True):
            cell = {"g": int(r["g"] or 0)}
            for s in TOTAL_STATS:
                cell[s] = round(float(r[s]), 1)
                cell[f"{s}_rank"] = int(r[f"{s}_rank"])
            blob[r["opponent_team"]] = cell
        out[wname] = blob
    return out


def trend(season: int, win: int = 4, stats: tuple[str, ...] = ("td", "recyd_g", "rshyd_g")) -> dict:
    """{stat: {defense_team: {role: [rank_by_week, ...]}}} — a REAL series.

    WHY THIS EXISTS. build() above returns four windows — season, L10, L5, L3 —
    and the drift chart on the Matchups page plots them left to right as if
    they were a timeline. They are not. They are NESTED: L3 is inside L5 is
    inside L10 is inside the season. A defense that got soft late is monotone
    across them BY CONSTRUCTION, so "the rank is falling" is the shape you get
    whether or not anything changed, and corroboration between the windows is
    much weaker evidence than it looks. The chart's own header already says so.

    This is the honest version: a fixed `win`-game rolling window ending at
    each week, so the series can fall AND rise, and two adjacent points are
    genuinely different samples rather than one containing the other.

    DISPLAY ONLY, deliberately. Each point uses the games played THROUGH that
    week, including that week — which is right for a history you are looking
    at, and would be leakage if anything scored off it. Nothing does: this is
    published under its own key and read by the drift chart. If a future
    component ever wants to SCORE off defensive trend, it needs a trailing
    version built the way nfl_features._roll does it, not this.

    Ranks only, and only the three stats the signal actually uses. The full
    cross-product (32 teams x 11 roles x 7 stats x 18 weeks) is a payload
    problem for a picture nobody reads seven stats off.
    """
    wk = _weekly(season).select(
        ["player_id", "position", "team", "opponent_team", "week",
         "receiving_tds", "rushing_tds", "receiving_yards", "rushing_yards"])
    for c in ("receiving_tds", "rushing_tds", "receiving_yards", "rushing_yards"):
        wk = wk.with_columns(pl.col(c).fill_null(0))
    wk = wk.join(depth_roles(season), on=["player_id", "team", "week"], how="inner")
    if wk.height == 0:
        return {}

    weeks = sorted(wk["week"].unique().to_list())
    # A window needs to be full before it means anything, so the series starts
    # at week `win` rather than drawing three points off one game each.
    weeks = [w for w in weeks if w >= win]
    if not weeks:
        return {}

    out: dict = {s: {} for s in stats}
    for i, w in enumerate(weeks):
        sub = wk.filter(pl.col("week").is_between(w - win + 1, w))
        if sub.height == 0:
            continue
        games = (sub.group_by("opponent_team")
                    .agg(pl.col("week").n_unique().alias("g"))
                    .rename({"opponent_team": "def_team"}))
        agg = (sub.group_by(["opponent_team", "role"]).agg(
                    (pl.col("receiving_tds") + pl.col("rushing_tds")).sum().alias("td"),
                    pl.col("receiving_yards").sum().alias("recyd"),
                    pl.col("rushing_yards").sum().alias("rshyd"))
                 .rename({"opponent_team": "def_team"})
                 .join(games, on="def_team", how="left")
                 .with_columns(
                     (pl.col("recyd") / pl.col("g").clip(1)).alias("recyd_g"),
                     (pl.col("rshyd") / pl.col("g").clip(1)).alias("rshyd_g")))
        for st in stats:
            if st not in agg.columns:
                continue
            ranked = agg.with_columns(
                pl.col(st).rank("min", descending=True).over("role").cast(pl.Int32).alias("rk"))
            for r in ranked.iter_rows(named=True):
                if st not in STATS_FOR_ROLE(r["role"]):
                    continue
                lane = out[st].setdefault(r["def_team"], {}).setdefault(r["role"], [])
                # Pad, so index == position in `weeks` for every team, even one
                # on a bye in the middle of the series.
                while len(lane) < i:
                    lane.append(None)
                lane.append(int(r["rk"]))
    # Square the ends off the same way, so the site can zip a series against
    # `weeks` without bounds-checking every lane.
    for st in out:
        for team in out[st].values():
            for lane in team.values():
                while len(lane) < len(weeks):
                    lane.append(None)
    out["weeks"] = weeks
    out["window"] = win
    return out


def current_roles(season: int) -> dict:
    """{player_id: role} as of the freshest week we have usage for.

    The site needs this to point a player at his own row in the DvP table.
    Deriving it browser-side from published usage would be a SECOND
    implementation of depth_roles(), and the failure mode is the bad kind:
    the table and the highlight disagree, both look internally consistent,
    and nothing errors. One source, shipped.
    """
    r = depth_roles(season)
    if r.height == 0 or "role" not in r.columns:
        return {}
    last = r["week"].max()
    return {row["player_id"]: row["role"]
            for row in r.filter(pl.col("week") == last).iter_rows(named=True)}


TOTAL_LABELS = {"td": "TD", "rectd": "RECTD", "rshtd": "RSHTD", "rec_g": "REC/G", "recyd_g": "RECYD/G", "rsha_g": "ATT/G",
                "rshyd_g": "RSHYDS/G", "rz_tgts": "RZ TGTS", "rz_car": "RZ CAR", "yds_g": "TOT YDS/G",
                "rec20": "20+ CATCH", "deep_rec": "DEEP CATCH", "rsh20": "20+ RUN", "xpl_pct": "XPL% ALLOWED", "xpl_off_pct": "XPL% OWN OFFENSE"}

ROLE_ORDER = ["WR1", "WR2", "WR3", "Other WR", "TE1", "TE2", "Other TE",
              "RB1", "RB2", "Other RB", "QB"]

STAT_LABELS = {
    "td": "TD", "rectd": "RECTD", "rshtd": "RSHTD",
    "rec_g": "REC/G", "recyd_g": "RECYD/G", "rsha_g": "ATT/G", "rshyd_g": "RSHYDS/G",
    "rz_tgts": "RZ TGTS", "rz_car": "RZ CAR",
    "rec20": "20+ CATCH", "deep_rec": "DEEP CATCH", "rsh20": "20+ RUN",
}


if __name__ == "__main__":
    d = build(2025)
    season = d["season"]
    print("teams:", len(season))
    for team in ("LA", "BAL"):
        if team not in season:
            continue
        print(f"\n=== {team} defense allows (2025 season) ===")
        print(f"{'ROLE':<10}{'TD':>6}{'RECTD':>8}{'RECYD/G':>10}{'RZ TGTS':>10}")
        for role in ROLE_ORDER:
            c = season[team].get(role)
            if not c:
                continue
            print(f"{role:<10}{c.get('td',0):>4.0f} #{c.get('td_rank','-'):<2}"
                  f"{c.get('rectd',0):>5.0f} #{c.get('rectd_rank','-'):<2}"
                  f"{c.get('recyd_g',0):>7.1f} #{c.get('recyd_g_rank','-'):<2}"
                  f"{c.get('rz_tgts',0):>7.0f} #{c.get('rz_tgts_rank','-'):<2}")
