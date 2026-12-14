#!/usr/bin/env python3
"""nfl_td_role_lane.py -- does the "matchup lane" earn a place in the fitted anytime-TD model (nfl_tuned_td / nfl_td_fit_v1)?

    python bots/nfl/nfl_td_role_lane.py [--cache DIR]

WHERE THIS CAME FROM (2026-12-13, Donovan's Week 14 sheet). His hand picks hit 12 TDs of 29 names against the model's 7.2 expected,
and the hitters shared a shape: the defense had been soft lately AGAINST HIS ROLE (WR1 vs WR1s, RB1 vs RB1s -- in the bottom
few in red-zone looks, yards, attempts and TDs a game allowed to that role) AND he owned real red-zone volume. The model's only
matchup inputs are team-level (f_opp_d_rec_td / f_opp_d_rush_td); the role table on the site is display only.

nfl_role_dvp.py already measured "TDs allowed to his role" on the hand-weighted score and found it flat (a 4-game count of a rare
event, median 0). This tests what that sweep did not: the same idea inside the LOGISTIC, at higher resolution (red-zone looks,
yards and volume allowed, ranked against the league each week), and as an INTERACTION with the player's own red-zone share.

Variants, each added on top of the production feature list:
    A  role TDs allowed                       f_oppr_dr_td
    B  A x his red-zone opportunities         lane_td_x_rz
    C  red-zone looks allowed to his role     f_oppr_dr_rz
    D  C x his red-zone opportunities         lane_rz_x_rz
    E  soft-matchup percentile: mean league percentile (1 = softest) of red-zone looks, yards, volume and TDs allowed to his role
    F  E x his red-zone opportunities         lane_pct_x_rz
    EF E and F together

Every allowed number goes through nfl_features._roll (previous FORM_W weeks, never week w); roles are trailing (nfl_role_dvp).
Percentiles are taken across defenses within (week, role), which uses only those trailing numbers. Graded twice: fit 2023-24 ->
test 2025, and fit 2023-25 -> test 2026 weeks 4-13. Metrics as nfl_tuned_td reports them: top-5 / top-15 hit rate per week,
best pick per game, AUC, log loss.

MEASURED 2026-12-13 -- NONE SHIPS.
    2025 (4,751 player-weeks): every variant flat or down. AUC 0.7354 production; best variant -0.0e-3 (F), worst -1.8e-3 (B).
    2026 wk4-13 (2,619): A +1.9e-3, B +2.8e-3, the rest within +-1.2e-3; top-5 DOWN for B and D. Up in one season only, inside noise.
    Holdout by soft-matchup quintile (both seasons pooled), production model, actual vs predicted:
        red-zone-heavy players (top 20% f_rz_opp): toughest 41.9 vs 37.1 ... softest 40.6 vs 37.5 -- no slope across the quintiles.
        everyone else: 14.8 / 14.8 / 14.4 / 15.8 / 14.9 -- flat.
    The composite is not broken (spread 0-1, sd 0.22, corr with implied_total 0.07); once a player's red-zone volume is known,
    how soft the defense has been to his role adds nothing to whether he scores. Same answer nfl_role_dvp.py got at lower
    resolution. One thing the table does show: the red-zone-heavy group beats this unshrunk logistic by ~2.5 points in every
    quintile -- worth checking against the shipped Platt + tail (slope 0.25 above the 95th pct) in td_fit.py.
"""
import argparse, math, sys
from pathlib import Path
import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import nfl_tuned_td as T                                  # noqa: E402
from nfl_td_v3_backtest import _prep, _topk, _auc         # noqa: E402
from nfl_features import _roll                            # noqa: E402
from tune_models import fit_logistic                      # noqa: E402

BASE = list(T.FEATS)
VARIANTS = {
    "production": [],
    "A role TD allowed": ["f_oppr_dr_td"],
    "B A x RZ opps": ["f_oppr_dr_td", "lane_td_x_rz"],
    "C role RZ looks allowed": ["f_oppr_dr_rz"],
    "D C x RZ opps": ["f_oppr_dr_rz", "lane_rz_x_rz"],
    "E soft-matchup pct": ["lane_pct"],
    "F E x RZ opps": ["lane_pct_x_rz"],
    "EF both": ["lane_pct", "lane_pct_x_rz"],
}


def add_lane(t: pl.DataFrame) -> pl.DataFrame:
    """Role red-zone looks / targets allowed (rolled), the league percentile composite, and the interactions. `t` is a whole
    nfl_features.build() season table: actual week-w usage columns (rz_opp, targets, ...) are only ever read here as what a
    defense ALLOWED, and only through _roll, so week w never sees itself."""
    if "role" not in t.columns:
        return t
    tt = t.with_columns([pl.col(c).cast(pl.Float64).fill_null(0.0) for c in ("rz_opp", "targets") if c in t.columns])
    d = (tt.filter(pl.col("role").is_not_null())
           .group_by(["opponent_team", "role", "week"])
           .agg(pl.col("rz_opp").sum().alias("dr_rz"), pl.col("targets").sum().alias("dr_tgt"))
           .with_columns((pl.col("opponent_team") + pl.lit("|") + pl.col("role")).alias("tr")))
    r = _roll(d.select(["tr", "week", "dr_rz", "dr_tgt"]), ["dr_rz", "dr_tgt"], by="tr", prefix="f_oppr_", gp="_g2")
    r = r.with_columns(pl.col("tr").str.split("|").list.get(0).alias("opponent_team"),
                       pl.col("tr").str.split("|").list.get(1).alias("role")).drop(["tr", "_g2"])
    t = t.join(r, on=["opponent_team", "role", "week"], how="left")
    for c in ("f_oppr_dr_td", "f_oppr_dr_rz", "f_oppr_dr_tgt", "f_oppr_dr_rec_yds", "f_oppr_dr_rush_yds", "f_oppr_dr_car"):
        if c not in t.columns:
            t = t.with_columns(pl.lit(0.0).alias(c))
        t = t.with_columns(pl.col(c).cast(pl.Float64).fill_null(0.0))
    is_rb = pl.col("role").cast(pl.Utf8).str.starts_with("RB")
    t = t.with_columns(pl.when(is_rb).then(pl.col("f_oppr_dr_rush_yds")).otherwise(pl.col("f_oppr_dr_rec_yds")).alias("_yds"),
                       pl.when(is_rb).then(pl.col("f_oppr_dr_car")).otherwise(pl.col("f_oppr_dr_tgt")).alias("_vol"))
    # League percentile within (week, role) across defenses: 1.0 = gives up the most to this role. One row per defense first,
    # so a defense facing five WR4s is not counted five times.
    comp = ["f_oppr_dr_rz", "_yds", "_vol", "f_oppr_dr_td"]
    dd = t.filter(pl.col("role").is_not_null()).group_by(["week", "role", "opponent_team"]).agg([pl.col(c).first() for c in comp])
    dd = dd.with_columns([((pl.col(c).rank("average").over(["week", "role"]) - 1) /
                           (pl.len().over(["week", "role"]) - 1).clip(1)).alias(f"_pct_{c}") for c in comp])
    dd = dd.with_columns((sum(pl.col(f"_pct_{c}") for c in comp) / len(comp)).alias("lane_pct")).select(["week", "role", "opponent_team", "lane_pct"])
    t = t.join(dd, on=["week", "role", "opponent_team"], how="left").with_columns(pl.col("lane_pct").fill_null(0.5))
    rz = pl.col("f_rz_opp").cast(pl.Float64).fill_null(0.0) if "f_rz_opp" in t.columns else pl.lit(0.0)
    return t.with_columns((pl.col("f_oppr_dr_td") * rz).alias("lane_td_x_rz"), (pl.col("f_oppr_dr_rz") * rz).alias("lane_rz_x_rz"),
                          (pl.col("lane_pct") * rz).alias("lane_pct_x_rz")).drop(["_yds", "_vol"])


def grade(tr: pl.DataFrame, te: pl.DataFrame, feats: list[str]) -> dict:
    T.FEATS[:] = feats
    Xtr, Xte = T.matrix(tr), T.matrix(te)
    mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
    w = fit_logistic((Xtr - mu) / sd, tr["hit"].to_numpy().astype(float), l2=20.0)
    z = ((Xte - mu) / sd) @ w[1:] + w[0]
    p = np.clip(1 / (1 + np.exp(-z)), 1e-6, 1 - 1e-6); y = te["hit"].to_numpy().astype(float)
    x = te.with_columns(pl.Series("score", z))
    (h5, n5), (h15, n15) = _topk(x, 5), _topk(x, 15)
    hit = n = 0
    for _, g in x.group_by("game_id"):
        hit += int(g.sort(["score", "player_id"], descending=[True, False]).head(1)["hit"][0]); n += 1
    names = feats + T.POSD
    return {"t5": 100 * h5 / n5, "t15": 100 * h15 / n15, "game": 100 * hit / n, "auc": _auc(x),
            "ll": float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))), "n": te.height,
            "w": {k: float(v) for k, v in zip(names, w[1:]) if k not in BASE and k not in T.POSD}}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--cache", default=str(Path.home() / ".cache/dash_nfl")); a = ap.parse_args()
    D = {}
    for s in (2023, 2024, 2025, 2026):
        t = add_lane(T.table(s, a.cache))
        d = _prep(t)
        D[s] = d.filter(pl.col("f_gp") >= 3) if "f_gp" in d.columns else d
    splits = {"2025 (fit 23-24)": (pl.concat([D[2023], D[2024]], how="diagonal_relaxed"), D[2025]),
              "2026 wk4-13 (fit 23-25)": (pl.concat([D[2023], D[2024], D[2025]], how="diagonal_relaxed"),
                                          D[2026].filter(pl.col("week").is_between(4, 13)))}
    for label, (tr, te) in splits.items():
        print(f"\n== {label}: {te.height} player-weeks, base {100 * te['hit'].mean():.1f}%")
        print(f"  {'variant':<26}{'top-5/wk':>9}{'top-15/wk':>10}{'best/game':>10}{'AUC':>8}{'logloss':>9}   new-term weights")
        base = None
        for name, extra in VARIANTS.items():
            r = grade(tr, te, BASE + extra)
            base = base or r
            d = f"  dAUC {1000 * (r['auc'] - base['auc']):+.1f}e-3" if name != "production" else ""
            ws = ", ".join(f"{k} {v:+.2f}" for k, v in r["w"].items())
            print(f"  {name:<26}{r['t5']:9.1f}{r['t15']:10.1f}{r['game']:10.1f}{r['auc']:8.4f}{r['ll']:9.4f}   {ws}{d}")
    T.FEATS[:] = BASE


if __name__ == "__main__":
    main()
