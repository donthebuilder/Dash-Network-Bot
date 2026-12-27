#!/usr/bin/env python3
"""nfl_td_one_voice.py -- ONE touchdown number: does a blend of the TD score and the fitted probability (plus the absence boost)
beat both on hit rate, and can it be read as a real percentage?

    python bots/nfl/nfl_td_one_voice.py [--cache DIR]

WHY (Donovan, 2026-12-13): "I want them all in the same voice ... I don't want to be looking at one thing thinking I'm getting it
from this source and it's coming from somewhere else." Today the card ranks by the TD score (nfl_td_v2, hand-weighted week
percentiles, 0-100; the call floor reads it: 67.5 when this was written, 67.0 for games dated 2026-12-29 or later) while the percentage people see priced is the fitted logistic (nfl_td_fit_v1,
p_td_fit). They disagree: v2 picks the very top better (2026 top-5/wk 77.1% vs 64.3%), the fit ranks the whole pool better (AUC
0.734 vs 0.725) and is the only one that is a probability. This measures the blend before anything ships.

Agreed with the gates thread (site, 2026-12-14): nothing the gates read changes -- components.TD f_rz_opp / f_gl_opp / f_xtd /
implied_total, depth, position, QBs in players, dvp, the frozen weekly matchup copies, nfl_td_log.pct. The one % is ADDED.

HOW. Per test season, both inputs are turned into the man's percent rank inside his week's pool (0-1), and the blend is
    blend = a * rank(TD score) + (1 - a) * rank(fitted logit, with absence features)
for a in 0 .. 1. `a` is chosen on 2025 (fit 2023-24); 2026 weeks 4-13 (fit 2023-25) is the confirmation, untouched by the choice.
The blend becomes a probability by Platt scaling learned on the 2025 rows and applied unchanged to 2026. Reported: top-5 / 10 /
15 / 30 a week, best pick per game, AUC, log loss, calibration by tenth, and the old 67.5 call line side by side with the same
number of men taken from the top of the blend.

MEASURED 2026-12-14 -- a = 0.25 (chosen on 2025 before 2026 was read).
                                   2025: top-5  top-15  best/gm  AUC      2026 wk4-13: top-5  top-15  best/gm  AUC
    TD score (v2, card today)            58.9   48.9    49.6     0.7310                74.0   58.0    51.7     0.7329
    TD probability (fit v1)              63.3   52.2    46.3     0.7354                68.0   58.0    53.8     0.7412
    blend a=0.25 (+ absence)             58.9   54.4    45.6     0.7399                68.0   58.0    56.6     0.7440
    blend a=0.5                          56.7   50.4    47.4     0.7400                72.0   56.7    54.5     0.7428
  The blend ranks the whole pool better than either input in both seasons (best AUC both years) and is the best single pick per
  game in 2026; v2 keeps the edge on 2026's top 5 (74 vs 68: three picks of fifty, inside the noise of a ten-week sample).
  As a percentage (Platt from 2025, unchanged on 2026): log loss 0.4389 vs base rate 0.5000; every tenth within 3 points
  (4>3 6>6 8>8 11>13 14>13 18>19 24>23 30>29 37>36 46>49).
  Call line on 2026: TD score 67.5+ took 654 men, 38.8% scored; the same count from the top of the one % 40.1%. One % 45%+:
  149 men, 57.0%. The 67.5 floor is measured against PRICE on the site (callFloor.js) and gets re-measured there, not here.
"""
import argparse, sys
from pathlib import Path
import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import nfl_tuned_td as T                                           # noqa: E402
from nfl_td_v3_backtest import _prep, _score, _auc, VARIANTS       # noqa: E402
from nfl_td_absence_lab import absence_frame                       # noqa: E402
from tune_models import fit_logistic                               # noqa: E402

ABS = ["sub_next", "next_inherit_rz", "sub_sim", "sub_inherit_rz"]
ALPHAS = [0.0, 0.25, 0.4, 0.5, 0.6, 0.75, 1.0]
SEASONS = (2023, 2024, 2025, 2026)
FLOOR = 67.5


def load(cache):
    D = {}
    for s in SEASONS:
        d = _prep(T.table(s, cache)); d = d.filter(pl.col("f_gp") >= 3) if "f_gp" in d.columns else d
        d = d.join(absence_frame(cache, s), on=["week", "player_id"], how="left")
        d = d.with_columns([pl.col(c).cast(pl.Float64).fill_null(0.0) for c in ABS])
        D[s] = _score(d, VARIANTS["v2 (published)"]).rename({"score": "v2"})     # 0-100, week percentiles, as the card reads it
    return D


def fit_z(tr, te, feats):
    T.FEATS[:] = feats
    Xtr, Xte = T.matrix(tr), T.matrix(te); mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
    w = fit_logistic((Xtr - mu) / sd, tr["hit"].to_numpy().astype(float), l2=20.0)
    return ((Xte - mu) / sd) @ w[1:] + w[0]


def wk_rank(col):
    return (pl.col(col).rank("average") / pl.len()).over("week")


def metrics(d, col):
    def topk(k):
        h = n = 0
        for _, g in d.group_by("week"):
            s = g.sort([col, "player_id"], descending=[True, False]).head(k); h += int(s["hit"].sum()); n += s.height
        return 100 * h / n
    h = n = 0
    for _, g in d.group_by("game_id"):
        h += int(g.sort([col, "player_id"], descending=[True, False]).head(1)["hit"][0]); n += 1
    return topk(5), topk(10), topk(15), topk(30), 100 * h / n, _auc(d.with_columns(pl.col(col).alias("score")))


def platt(x, y):
    ab = fit_logistic(np.asarray(x).reshape(-1, 1), np.asarray(y, dtype=float), l2=0.01)
    return lambda v: 1 / (1 + np.exp(-(ab[0] + ab[1] * np.asarray(v))))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--cache", default=str(Path.home() / ".cache/dash_nfl")); a = ap.parse_args()
    D = load(a.cache)
    base = list(T.FEATS[:16])
    tests = {"2025 (fit 23-24) -- picks a": ((2023, 2024), D[2025]),
             "2026 wk4-13 (fit 23-25) -- confirmation": ((2023, 2024, 2025), D[2026].filter(pl.col("week").is_between(4, 13)))}
    frames = {}
    for label, (tr_s, te) in tests.items():
        tr = pl.concat([D[x] for x in tr_s], how="diagonal_relaxed")
        te = te.with_columns(pl.Series("fit_prod", fit_z(tr, te, base)), pl.Series("fit_abs", fit_z(tr, te, base + ABS)))
        te = te.with_columns(wk_rank("v2").alias("r_v2"), wk_rank("fit_abs").alias("r_fit"))
        for al in ALPHAS:
            te = te.with_columns((al * pl.col("r_v2") + (1 - al) * pl.col("r_fit")).alias(f"blend_{al}"))
        frames[label] = te
        print(f"\n== {label}: {te.height} player-weeks, base {100 * te['hit'].mean():.1f}%")
        print(f"  {'ranking':<38}{'top-5':>7}{'top-10':>8}{'top-15':>8}{'top-30':>8}{'best/gm':>9}{'AUC':>8}")
        rows = [("TD score (card today, v2)", "v2"), ("TD probability today (fit v1)", "fit_prod"), ("TD probability + absence", "fit_abs")]
        rows += [(f"blend a={al} (score weight)", f"blend_{al}") for al in ALPHAS[1:-1]]
        for name, col in rows:
            m = metrics(te, col)
            print(f"  {name:<38}{m[0]:7.1f}{m[1]:8.1f}{m[2]:8.1f}{m[3]:8.1f}{m[4]:9.1f}{m[5]:8.4f}")
    T.FEATS[:] = base

    # pick a on 2025 by the mean of top-5, top-15 and best pick per game (the three things a card is used for), AUC as tiebreak
    t25 = frames["2025 (fit 23-24) -- picks a"]
    score = {al: (lambda m: (m[0] + m[2] + m[4]) / 3 + m[5])(metrics(t25, f"blend_{al}")) for al in ALPHAS[1:-1]}
    best = max(score, key=score.get)
    col = f"blend_{best}"
    t26 = frames["2026 wk4-13 (fit 23-25) -- confirmation"]
    P = platt(t25[col].to_numpy(), t25["hit"].to_numpy())
    p = np.clip(P(t26[col].to_numpy()), 1e-6, 1 - 1e-6); y = t26["hit"].to_numpy().astype(float)
    ll = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))); br = y.mean()
    print(f"\n== CHOSEN on 2025: a = {best}. As a percentage on 2026 (Platt learned on 2025, applied unchanged):")
    print(f"  log loss {ll:.4f} vs base rate {float(-(br * np.log(br) + (1 - br) * np.log(1 - br))):.4f}")
    o = np.argsort(p); k = len(o) // 10
    print("  calibration by tenth (said > happened): " + " ".join(
        f"{100 * p[o[i * k:(i + 1) * k if i < 9 else None]].mean():.0f}>{100 * y[o[i * k:(i + 1) * k if i < 9 else None]].mean():.0f}" for i in range(10)))
    t26 = t26.with_columns(pl.Series("one_pct", p))
    callers = t26.filter(pl.col("v2") >= FLOOR)
    print(f"\n== THE CALL LINE on 2026 wk4-13: TD score {FLOOR}+ took {callers.height} men, {100 * callers['hit'].mean():.1f}% scored")
    same = []
    for _, g in t26.group_by("week"):
        nwk = g.filter(pl.col("v2") >= FLOOR).height
        same.append(g.sort(["one_pct", "player_id"], descending=[True, False]).head(nwk))
    same = pl.concat(same)
    print(f"  the same count each week from the top of the one %: {same.height} men, {100 * same['hit'].mean():.1f}% scored; "
          f"lowest one % taken {100 * same['one_pct'].min():.1f}%")
    for cut in (0.40, 0.45, 0.50):
        x = t26.filter(pl.col("one_pct") >= cut)
        print(f"  one % at {int(cut * 100)}%+: {x.height} men, {100 * x['hit'].mean():.1f}% scored" if x.height else f"  one % at {int(cut * 100)}%+: none")


if __name__ == "__main__":
    main()
