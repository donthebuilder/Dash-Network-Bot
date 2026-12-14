#!/usr/bin/env python3
"""nfl_td_absence_lab.py -- two of Donovan's reads, measured against the fitted anytime-TD model.

    python bots/nfl/nfl_td_absence_lab.py [--cache DIR]

WHERE THESE CAME FROM (2026-12-13, after his Week 14 sheet hit 19 TDs of 35 names against the model's 9.0):

  SAME TYPE, NOT SAME POSITION. "Jahmyr Gibbs went out and Jameson Williams scores two -- they used him in the same type of role.
  Gibbs is a speedster, Williams is a speedster." The model's only absence idea (nfl_tuned_td --out-feats) sums the missing
  man's volume onto the team; it never asks WHO inherits it. Here every absent regular gets a play-type profile from his
  trailing touches, every healthy teammate is scored by how close his own profile is, and the closest one is graded against the
  model -- beside the plain next man up at the absent man's position. The interesting rows are the ones where those differ.

  BACKUP-QB CHEMISTRY. "He's the backup -- who does he practice with, who's that second-team number one?" There is no practice
  data. The stand-in is what the play-by-play does have: every earlier target that QB threw (relief, garbage time, prior starts,
  prior seasons). In a game a backup starts, a receiver whose share of THAT QB's past targets runs ahead of his normal share is
  "the backup's guy", and he is graded against the model.

GRADING. Each test season is predicted by the production feature list fit on the seasons before it (2024 <- 2023, 2025 <- 2023-24,
2026 <- 2023-25), so every row has an out-of-sample model probability. A group "beats the model" by its actual TD rate minus its
mean predicted rate. Everything a row reads is trailing (weeks before w); the absent-man test reads the week-w roster only to
know who is missing, the same way with_out() in nfl_tuned_td does.

MEASURED 2026-12-13 (12,998 graded player-weeks, 2024-26):
  Teammates of an absent regular, actual TD rate vs out-of-sample model:
      no teammate out (baseline)       19.2 vs 19.3   -0.2
      most similar teammate            31.4 vs 22.3   +9.1 (+-4.1)    next man up, same position   35.3 vs 25.6  +9.8 (+-4.5)
      both, same guy                   37.3 vs 24.1  +13.2 (+-6.1)
      most similar, different position 23.3 vs 22.9   +0.4 (+-7.8)    <- the cross-position "Jameson case" does NOT hold up
      absent man is an RB -> most similar teammate  46.5 vs 22.7  +23.7 (+-7.9), n=99
  The model prices the fill-in on his OLD (trailing) usage, so it is low on him the week the man ahead of him sits.
  Backup-QB chemistry: flat (backup's guy +1.0 +-7.0). Receivers under a backup with no target history: 10.2 vs 13.3, -3.1 (+-2.4).
  In the fitted model (dAUC vs production): next-man-up + inherited RZ +2.1e-3 (2025) / +1.6e-3 (2026); similarity + inherited RZ
  +1.4e-3 / +1.5e-3; both +2.0e-3 / +1.8e-3; log loss better in both seasons; the existing team-level --out-feats +0.3 / +0.5.
  Backup starts by role (266 team-games, vs model): TE1 +5.9 (+-4.6); depth WR (4th+) -4.1 (+-3.0); TE2/depth TE -2.0 (+-3.1);
  WR1/WR2/RB1 +2 to +4, inside noise. A backup leans on the TE1, not the gadget and depth guys.
  Up in BOTH holdouts -- a candidate for nfl_td_fit_v2. Live use needs the week's OUT list (nfl_injuries), not a missing row.
"""
import argparse, sys
from pathlib import Path
import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import nfl_tuned_td as T                                  # noqa: E402
from nfl_td_v3_backtest import _prep                      # noqa: E402
from tune_models import fit_logistic                      # noqa: E402

PROFILE = ["rush_sh", "out_rush_sh", "adot", "screen_sh", "deep_sh", "rz_sh", "yac"]
SEASONS = (2023, 2024, 2025, 2026)


def pbp(cache, s):
    return pl.read_parquet(Path(cache) / f"pbp_{s}.parquet")


def touches(p):
    """One row per target or designed rush: player, team, week, the play-type facts the profile is built from."""
    t = p.filter(pl.col("receiver_player_id").is_not_null(), pl.col("play_type") == "pass").select(
        pl.col("receiver_player_id").alias("player_id"), pl.col("posteam").alias("team"), "season", "week",
        pl.lit(0).alias("rush"), pl.lit(0).alias("out_rush"), pl.col("air_yards").fill_null(0).alias("ay"),
        (pl.col("yardline_100") <= 20).cast(pl.Int8).alias("rz"), pl.col("yards_after_catch").fill_null(0).alias("yac"))
    r = p.filter(pl.col("rusher_player_id").is_not_null(), pl.col("play_type") == "run", pl.col("qb_scramble") != 1,
                 pl.col("qb_kneel") != 1).select(
        pl.col("rusher_player_id").alias("player_id"), pl.col("posteam").alias("team"), "season", "week",
        pl.lit(1).alias("rush"), pl.col("run_location").is_in(["left", "right"]).cast(pl.Int8).alias("out_rush"),
        pl.lit(None, dtype=pl.Float64).alias("ay"), (pl.col("yardline_100") <= 20).cast(pl.Int8).alias("rz"),
        pl.lit(None, dtype=pl.Float64).alias("yac"))
    return pl.concat([t.with_columns(pl.col("ay").cast(pl.Float64), pl.col("yac").cast(pl.Float64)), r], how="vertical_relaxed")


def profiles(tch, w):
    """Trailing play-type profile per player from touches before week w, standardized across the league."""
    h = tch.filter(pl.col("week") < w)
    g = h.group_by("player_id").agg(
        pl.len().alias("n"), pl.col("rush").mean().alias("rush_sh"),
        (pl.col("out_rush").sum() / pl.col("rush").sum().clip(1)).alias("out_rush_sh"),
        pl.col("ay").filter(pl.col("rush") == 0).mean().alias("adot"),
        (pl.col("ay").filter(pl.col("rush") == 0) <= 0).mean().alias("screen_sh"),
        (pl.col("ay").filter(pl.col("rush") == 0) >= 15).mean().alias("deep_sh"),
        pl.col("rz").mean().alias("rz_sh"), pl.col("yac").filter(pl.col("rush") == 0).mean().alias("yac")).filter(pl.col("n") >= 12)
    g = g.with_columns([pl.col(c).cast(pl.Float64).fill_null(pl.col(c).mean()) for c in PROFILE])
    return g.with_columns([((pl.col(c) - pl.col(c).mean()) / (pl.col(c).std() + 1e-9)).alias(c) for c in PROFILE])


def predictions(cache):
    D = {}
    for s in SEASONS:
        d = _prep(T.table(s, cache))
        D[s] = d.filter(pl.col("f_gp") >= 3) if "f_gp" in d.columns else d
    feats = list(T.FEATS[:16]); T.FEATS[:] = feats
    out = []
    for s in SEASONS[1:]:
        tr = pl.concat([D[x] for x in SEASONS if x < s], how="diagonal_relaxed"); te = D[s]
        Xtr, Xte = T.matrix(tr), T.matrix(te); mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
        w = fit_logistic((Xtr - mu) / sd, tr["hit"].to_numpy().astype(float), l2=20.0)
        out.append(te.with_columns(pl.Series("pred", 1 / (1 + np.exp(-(((Xte - mu) / sd) @ w[1:] + w[0]))))))
    return pl.concat(out, how="diagonal_relaxed")


def summarize(label, d):
    if d.height == 0:
        print(f"    {label:<46} n=0"); return
    a, m = 100 * d["hit"].mean(), 100 * d["pred"].mean()
    se = 100 * (d["pred"] * (1 - d["pred"])).sum() ** 0.5 / d.height
    print(f"    {label:<46} n={d.height:5d}   actual {a:5.1f}%   model {m:5.1f}%   gap {a - m:+5.1f}  (+-{1.96 * se:.1f})")


def absence_test(P, cache):
    rows = []
    for s in SEASONS[1:]:
        p = pbp(cache, s); tch = touches(p)
        ps = P.filter(pl.col("season") == s)
        tbl = T.table(s, cache).select(["player_id", "team", "week", "position", "f_targets", "f_carries"])
        for w in sorted(ps["week"].unique().to_list()):
            prof = profiles(tch, w)
            if prof.height == 0:
                continue
            now = tbl.filter(pl.col("week") == w); prev_w = tbl.filter(pl.col("week") < w)
            for team in now["team"].unique().to_list():
                tw = prev_w.filter(pl.col("team") == team)
                if tw.height == 0:
                    continue
                last = tw.filter(pl.col("week") == tw["week"].max())
                here = set(now.filter(pl.col("team") == team)["player_id"].to_list())
                gone = last.filter(~pl.col("player_id").is_in(list(here)), pl.col("position").is_in(["RB", "WR", "TE"]),
                                   (pl.col("f_targets").fill_null(0) >= 4) | (pl.col("f_carries").fill_null(0) >= 8))
                gone = gone.join(prof, on="player_id", how="inner")
                mates = ps.filter(pl.col("team") == team, pl.col("week") == w).join(prof, on="player_id", how="inner")
                if gone.height == 0 or mates.height == 0:
                    continue
                for g in gone.iter_rows(named=True):
                    gv = np.array([g[c] for c in PROFILE])
                    M = mates.select(PROFILE).to_numpy()
                    sim = M @ gv / (np.linalg.norm(M, axis=1) * np.linalg.norm(gv) + 1e-9)
                    m2 = mates.with_columns(pl.Series("sim", sim), pl.lit(g["position"]).alias("gone_pos"))
                    best = m2.sort("sim", descending=True).head(1)["player_id"][0]
                    same = m2.filter(pl.col("position") == g["position"])
                    nxt = same.sort(pl.col("f_carries" if g["position"] == "RB" else "f_targets"), descending=True).head(1)["player_id"].to_list()
                    nxt = nxt[0] if nxt else None
                    for r in m2.iter_rows(named=True):
                        rows.append({"season": s, "week": w, "player_id": r["player_id"], "hit": r["hit"], "pred": r["pred"],
                                     "position": r["position"], "gone_pos": g["position"], "sim": r["sim"],
                                     "is_best": r["player_id"] == best, "is_next": r["player_id"] == nxt})
    A = pl.DataFrame(rows).unique(subset=["season", "week", "player_id"], keep="first") if rows else pl.DataFrame()
    print("\n== SAME TYPE vs SAME POSITION: teammates of an absent regular (2024-26, model fit on earlier seasons)")
    summarize("everyone, no teammate out (baseline)", P.join(A.select(["season", "week", "player_id"]), on=["season", "week", "player_id"], how="anti") if A.height else P)
    if A.height == 0:
        return
    summarize("most similar teammate (any position)", A.filter(pl.col("is_best")))
    summarize("next man up, same position", A.filter(pl.col("is_next")))
    summarize("most similar AND next man up (same guy)", A.filter(pl.col("is_best") & pl.col("is_next")))
    summarize("most similar, NOT next man up (the Jameson case)", A.filter(pl.col("is_best") & ~pl.col("is_next")))
    summarize("  ... and a different position", A.filter(pl.col("is_best") & (pl.col("position") != pl.col("gone_pos"))))
    summarize("next man up, NOT most similar", A.filter(pl.col("is_next") & ~pl.col("is_best")))
    summarize("high similarity (>0.5), any role", A.filter(pl.col("sim") > 0.5))
    summarize("other teammates", A.filter(~pl.col("is_best") & ~pl.col("is_next")))
    for gp in ("RB", "WR", "TE"):
        summarize(f"most similar, when the absent man is a {gp}", A.filter(pl.col("is_best") & (pl.col("gone_pos") == gp)))


def backup_test(P, cache):
    allp = {s: pbp(cache, s) for s in (2022,) + SEASONS}
    rows = []
    for s in SEASONS[1:]:
        p = allp[s]
        db = p.filter(pl.col("qb_dropback") == 1, pl.col("passer_player_id").is_not_null())
        starter = (db.group_by(["game_id", "posteam", "week", "passer_player_id"]).agg(pl.len().alias("n"))
                     .sort("n", descending=True).group_by(["game_id", "posteam"]).head(1))
        ps = P.filter(pl.col("season") == s)
        for r in starter.iter_rows(named=True):
            w, team, qb = r["week"], r["posteam"], r["passer_player_id"]
            prior = db.filter(pl.col("posteam") == team, pl.col("week") < w)
            if prior.height < 150:
                continue
            primary = prior.group_by("passer_player_id").agg(pl.len().alias("n")).sort("n", descending=True)["passer_player_id"][0]
            if qb == primary:
                continue
            hist = pl.concat([allp[x].filter(pl.col("passer_player_id") == qb, pl.col("receiver_player_id").is_not_null())
                              for x in allp if x < s] +
                             [p.filter(pl.col("passer_player_id") == qb, pl.col("receiver_player_id").is_not_null(), pl.col("week") < w)],
                             how="vertical_relaxed")
            team_t = p.filter(pl.col("posteam") == team, pl.col("week") < w, pl.col("receiver_player_id").is_not_null())
            norm = team_t.group_by("receiver_player_id").agg(pl.len().alias("t")).with_columns((pl.col("t") / team_t.height).alias("norm_sh"))
            chem = (hist.group_by("receiver_player_id").agg(pl.len().alias("c")).with_columns((pl.col("c") / max(hist.height, 1)).alias("chem_sh"))
                    if hist.height >= 15 else None)
            g = ps.filter(pl.col("team") == team, pl.col("week") == w).join(norm.rename({"receiver_player_id": "player_id"}), on="player_id", how="left")
            if chem is not None:
                g = g.join(chem.rename({"receiver_player_id": "player_id"}), on="player_id", how="left")
            else:
                g = g.with_columns(pl.lit(None, dtype=pl.Float64).alias("chem_sh"))
            for x in g.iter_rows(named=True):
                rows.append({"season": s, "week": w, "player_id": x["player_id"], "hit": x["hit"], "pred": x["pred"],
                             "position": x["position"], "norm_sh": x["norm_sh"] or 0.0, "chem_sh": x["chem_sh"],
                             "hist": hist.height})
    B = pl.DataFrame(rows)
    print("\n== BACKUP-QB CHEMISTRY: receivers in games the usual starter did not start (2024-26)")
    if B.height == 0:
        print("    no backup starts found"); return
    print(f"    {B.select(['season', 'week']).unique().height} season-weeks with at least one backup start")
    summarize("all receivers in backup starts", B)
    H = B.filter(pl.col("chem_sh").is_not_null())
    summarize("backup has history (15+ past targets)", H)
    summarize("backup's guy (his share >= normal + 5 pts)", H.filter(pl.col("chem_sh") >= pl.col("norm_sh") + 0.05))
    summarize("backup's guy, top share of his past targets", H.sort("chem_sh", descending=True).group_by(["season", "week", "hist"]).head(1))
    summarize("backup barely threw to him (<= normal - 5 pts)", H.filter(pl.col("chem_sh") <= pl.col("norm_sh") - 0.05))
    summarize("backup with no history (debut-ish)", B.filter(pl.col("chem_sh").is_null()))


def absence_frame(cache, s):
    """Per present RB/WR/TE player-week on a team missing a regular: best similarity to an absent man (sub_sim), whether he is
    the next man up at that man's position (sub_next), and the absent man's trailing red-zone opportunities (gone_rz)."""
    tch = touches(pbp(cache, s))
    tbl = T.table(s, cache).select(["player_id", "team", "week", "position", "f_targets", "f_carries", "f_rz_opp"])
    rows = []
    for w in sorted(tbl["week"].unique().to_list()):
        prof = profiles(tch, w)
        if prof.height == 0:
            continue
        now = tbl.filter(pl.col("week") == w); prev_w = tbl.filter(pl.col("week") < w)
        for team in now["team"].unique().to_list():
            tw = prev_w.filter(pl.col("team") == team)
            if tw.height == 0:
                continue
            last = tw.filter(pl.col("week") == tw["week"].max())
            here = now.filter(pl.col("team") == team, pl.col("position").is_in(["RB", "WR", "TE"]))
            gone = last.filter(~pl.col("player_id").is_in(here["player_id"].to_list()), pl.col("position").is_in(["RB", "WR", "TE"]),
                               (pl.col("f_targets").fill_null(0) >= 4) | (pl.col("f_carries").fill_null(0) >= 8)).join(prof, on="player_id", how="inner")
            mates = here.join(prof, on="player_id", how="inner")
            if gone.height == 0 or mates.height == 0:
                continue
            M = mates.select(PROFILE).to_numpy()
            for g in gone.iter_rows(named=True):
                gv = np.array([g[c] for c in PROFILE])
                sim = M @ gv / (np.linalg.norm(M, axis=1) * np.linalg.norm(gv) + 1e-9)
                same = mates.with_columns(pl.Series("sim", sim)).filter(pl.col("position") == g["position"])
                key = "f_carries" if g["position"] == "RB" else "f_targets"
                nxt = same.sort(pl.col(key).fill_null(0), descending=True).head(1)["player_id"].to_list()
                for pid, sm in zip(mates["player_id"].to_list(), sim):
                    rows.append({"week": w, "player_id": pid, "sub_sim": float(max(sm, 0.0)), "sub_next": int(bool(nxt) and pid == nxt[0]),
                                 "gone_rz": float(g["f_rz_opp"] or 0.0)})
    if not rows:
        return pl.DataFrame(schema={"week": pl.Int32, "player_id": pl.Utf8, "sub_sim": pl.Float64, "sub_next": pl.Int64, "gone_rz": pl.Float64})
    f = pl.DataFrame(rows).group_by(["week", "player_id"]).agg(pl.col("sub_sim").max(), pl.col("sub_next").max(),
        (pl.col("gone_rz") * pl.col("sub_sim")).max().alias("sub_inherit_rz"), pl.col("gone_rz").max())
    return f.with_columns(pl.col("week").cast(pl.Int32), (pl.col("sub_next") * pl.col("gone_rz")).alias("next_inherit_rz"))


VARIANTS = {"production": [], "team-level out (existing --out-feats)": ["tm_out_tgt", "tm_out_car", "tm_out_rz"],
            "next man up + inherited RZ": ["sub_next", "next_inherit_rz"],
            "same type: similarity + inherited RZ": ["sub_sim", "sub_inherit_rz"],
            "both": ["sub_next", "next_inherit_rz", "sub_sim", "sub_inherit_rz"]}


def model_test(cache):
    from nfl_tuned_td import with_out
    from nfl_td_v3_backtest import _topk, _auc
    D = {}
    for s in SEASONS:
        d = _prep(T.table(s, cache)); d = d.filter(pl.col("f_gp") >= 3) if "f_gp" in d.columns else d
        d = with_out(d).join(absence_frame(cache, s), on=["week", "player_id"], how="left")
        D[s] = d.with_columns([pl.col(c).cast(pl.Float64).fill_null(0.0) for c in ("sub_sim", "sub_next", "sub_inherit_rz", "next_inherit_rz")])
    base = list(T.FEATS[:16])
    print("\n== IN THE MODEL: absence features added to the fitted TD model")
    for label, tr_s, te in (("2025 (fit 23-24)", (2023, 2024), D[2025]), ("2026 wk4-13 (fit 23-25)", (2023, 2024, 2025), D[2026].filter(pl.col("week").is_between(4, 13)))):
        tr = pl.concat([D[x] for x in tr_s], how="diagonal_relaxed")
        print(f"  {label}: {te.height} player-weeks")
        print(f"    {'variant':<40}{'top-5':>7}{'top-15':>8}{'top-30':>8}{'AUC':>8}{'logloss':>9}   new weights")
        b = None
        for name, extra in VARIANTS.items():
            T.FEATS[:] = base + extra
            Xtr, Xte = T.matrix(tr), T.matrix(te); mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
            w = fit_logistic((Xtr - mu) / sd, tr["hit"].to_numpy().astype(float), l2=20.0)
            z = ((Xte - mu) / sd) @ w[1:] + w[0]; p = np.clip(1 / (1 + np.exp(-z)), 1e-6, 1 - 1e-6); y = te["hit"].to_numpy().astype(float)
            x = te.with_columns(pl.Series("score", z)); auc = _auc(x); b = b if b is not None else auc
            ll = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
            ws = ", ".join(f"{k} {v:+.2f}" for k, v in zip(T.FEATS + T.POSD, w[1:]) if k in extra)
            print(f"    {name:<40}{100 * _topk(x, 5)[0] / _topk(x, 5)[1]:7.1f}{100 * _topk(x, 15)[0] / _topk(x, 15)[1]:8.1f}"
                  f"{100 * _topk(x, 30)[0] / _topk(x, 30)[1]:8.1f}{auc:8.4f}{ll:9.4f}   {ws}  dAUC {1000 * (auc - b):+.1f}e-3")
    T.FEATS[:] = base


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--cache", default=str(Path.home() / ".cache/dash_nfl")); a = ap.parse_args()
    P = predictions(a.cache)
    print(f"graded pool: {P.height} RB/WR/TE player-weeks, 2024-26, base {100 * P['hit'].mean():.1f}%, model {100 * P['pred'].mean():.1f}%")
    absence_test(P, a.cache)
    backup_test(P, a.cache)
    model_test(a.cache)


if __name__ == "__main__":
    main()
