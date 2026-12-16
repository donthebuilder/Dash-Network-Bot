#!/usr/bin/env python3
"""td_one.py -- THE ONE TOUCHDOWN NUMBER (nfl_td_one_v1): one calibrated anytime-TD percentage per player, the number the card,
the site and Discord can all speak with.

    python bots/nfl/td_one.py --save            # fit and write models/nfl_td_one_v1.json
    score_week(tbl, v2, season, week, out_ids)  # {player_id: probability}, read by nfl_bot.build_payload

WHY (Donovan, 2026-12-13: "I want them all in the same voice ... I don't want to be looking at one thing thinking I'm getting it from
this source and it's coming from somewhere else"). The card ranked by the TD score (nfl_td_v2) while the percentage on offer was a
separate fitted logistic (nfl_td_fit_v1) that ranked nothing. This is both, as one number:

    blend = MIX * rank(TD score) + (1 - MIX) * rank(fitted logit with the absence terms)        ranks inside the week's pool
    r     = the man's rank on the blend inside the week (0-1);  q = the normal quantile of r (stretches the top and the bottom)
    one   = 1 / (1 + exp(-(a + b_rank * r + b_stretch * q)))

MEASURED (bots/nfl/nfl_td_one_voice.py, 2026-12-14). Overall ranking (AUC) better than either input in 2025 and in 2026; MIX = 0.5
chosen inside 2026 on weeks 4-8 and confirmed on weeks 9-14 (top-5 a week 76.7%, the TD score alone 76.7%, the fit alone 63.3%;
best pick per game 55.3 vs 54.1 / 52.9).
THE TOP END. A plain Platt on the rank capped every man near 51% (rank tops out at 1), so McCaffrey and the 20th back read the
same. The stretch term q lets the top climb while the ORDER stays the 50/50 order; how much stretch is fit, not chosen
(calibrated on 2025 + 2026 weeks 4-8, graded on 2026 weeks 9-14 never seen): top pick a week said 66 / scored 100 (2025: 65 /
72), top 5 said 60 / 77 (2025: 60 / 54), top 15 said 53 / 56 (2025: 54 / 51), every tenth within 6 points.

THE ABSENCE TERMS (bots/nfl/nfl_td_absence_lab.py). When a regular sits, the man who inherits his work scores well above what his
OLD usage says: most similar teammate +9.1 points over the model, next man up +9.8, an RB out -> the most similar RB 46.5% vs
22.7%. Four terms: sub_sim (play-type similarity to the absent man), sub_next (next man up at his position), and each times the
absent man's red-zone looks a game. Training reads "absent" as a regular with a row in his club's previous game and none that week;
live reads the ESPN report's OUT list (OUT / IR / SUSP / PUP / NFI, plus Doubtful) for every week of an absence. The two differ in
weeks 2+ of an absence, on purpose: see FIRST_MISS (replayed 2026-12-15, live's rule is the closer one). Both go through
absence_rows() below, on the same play-by-play usage, so the terms themselves cannot drift.

THE GATES (site, agreed 2026-12-14) read components.TD f_rz_opp / f_gl_opp / f_xtd / implied_total, depth, position, the dvp
tables and nfl_td_log.pct. None of that changes: this number is ADDED to each row as td_pct.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))

MODEL = HERE.parent / "models" / "nfl_td_one_v1.json"
VERSION = "nfl_td_one_v1"
MIX = 0.5                       # share of the TD score's rank in the blend
PROFILE = ["rush_sh", "out_rush_sh", "adot", "screen_sh", "deep_sh", "rz_sh", "yac"]
ABS = ["sub_next", "next_inherit_rz", "sub_sim", "sub_inherit_rz"]
POS = ("RB", "WR", "TE")
WIN = 4                         # trailing weeks for usage (nfl_features.FORM_W)
MIN_TOUCH = 12                  # touches before week w for a profile to exist
REG_TGT, REG_CAR = 4.0, 8.0     # a "regular": this many targets or carries a game over the window
ABSENT_CODES = frozenset({"OUT", "IR", "SUSP", "PUP", "NFI", "D"})
# FIRST_MISS (2026-12-15 audit, OFF ON PURPOSE). train_absence counts a regular as absent only in the week he first sits (a row in
# his club's previous game, none this week). Live reads every man the report lists OUT who touched the ball in the last WIN
# calendar weeks, so in weeks 2-4 of an absence his fill-in still gets sub_next / next_inherit_rz, which training never gave
# there, on top of a trailing form that already holds his starts. FIRST_MISS = True makes live match training (absent only when
# he touched the ball in his club's LAST game). REPLAYED 2026 weeks 4-14 through the bot's week path, injuries = the truth: the
# 90 fill-ins who would lose the boost (week 2+ of an absence) SCORED 35 of 90 (38.9%); the live rule says 36.3%, the trained
# rule 31.5%; AUC 0.7405 -> 0.7396, top-5 a week 41 -> 40 of 55. The "double count" is not over-saying them: the fill-in keeps
# inheriting the work. So live stays as it is (False); the right fix is the next refit training absence over EVERY missed week
# (live's rule), not live copying training's. True = the trained rule.
FIRST_MISS = False


# ── play-by-play usage ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def touches(p: pl.DataFrame) -> pl.DataFrame:
    """One row per target or designed rush (no scrambles, no kneels): player, team, week and the play-type facts."""
    t = p.filter(pl.col("receiver_player_id").is_not_null(), pl.col("play_type") == "pass").select(
        pl.col("receiver_player_id").alias("player_id"), pl.col("posteam").alias("team"), "week",
        pl.lit(0).alias("rush"), pl.lit(0).alias("out_rush"), pl.col("air_yards").cast(pl.Float64).fill_null(0).alias("ay"),
        (pl.col("yardline_100") <= 20).cast(pl.Int8).alias("rz"), pl.col("yards_after_catch").cast(pl.Float64).fill_null(0).alias("yac"))
    r = p.filter(pl.col("rusher_player_id").is_not_null(), pl.col("play_type") == "run",
                 pl.col("qb_scramble").fill_null(0) != 1, pl.col("qb_kneel").fill_null(0) != 1).select(
        pl.col("rusher_player_id").alias("player_id"), pl.col("posteam").alias("team"), "week",
        pl.lit(1).alias("rush"), pl.col("run_location").is_in(["left", "right"]).cast(pl.Int8).alias("out_rush"),
        pl.lit(None, dtype=pl.Float64).alias("ay"), (pl.col("yardline_100") <= 20).cast(pl.Int8).alias("rz"),
        pl.lit(None, dtype=pl.Float64).alias("yac"))
    return pl.concat([t, r], how="vertical_relaxed").with_columns(pl.col("week").cast(pl.Int32))


def profiles(tch: pl.DataFrame, w: int) -> pl.DataFrame:
    """Play-type profile per player from his touches before week w, standardized across the league."""
    h = tch.filter(pl.col("week") < w)
    if h.height == 0:
        return pl.DataFrame(schema={"player_id": pl.Utf8, **{c: pl.Float64 for c in PROFILE}})
    rec = pl.col("rush") == 0
    g = h.group_by("player_id").agg(
        pl.len().alias("n"), pl.col("rush").mean().alias("rush_sh"),
        (pl.col("out_rush").sum() / pl.col("rush").sum().clip(1)).alias("out_rush_sh"),
        pl.col("ay").filter(rec).mean().alias("adot"), (pl.col("ay").filter(rec) <= 0).mean().alias("screen_sh"),
        (pl.col("ay").filter(rec) >= 15).mean().alias("deep_sh"), pl.col("rz").mean().alias("rz_sh"),
        pl.col("yac").filter(rec).mean().alias("yac")).filter(pl.col("n") >= MIN_TOUCH)
    g = g.with_columns([pl.col(c).cast(pl.Float64).fill_null(pl.col(c).mean()).fill_null(0.0) for c in PROFILE])
    return g.with_columns([((pl.col(c) - pl.col(c).mean()) / (pl.col(c).std().fill_null(0) + 1e-9)).alias(c) for c in PROFILE]).drop("n")


def usage(tch: pl.DataFrame, w: int) -> pl.DataFrame:
    """Per player over the WIN weeks before w (games = weeks he touched the ball): targets, carries and red-zone looks a game,
    and the club he last played for."""
    h = tch.filter(pl.col("week").is_between(w - WIN, w - 1))
    if h.height == 0:
        return pl.DataFrame(schema={"player_id": pl.Utf8, "team": pl.Utf8, "tgt_g": pl.Float64, "car_g": pl.Float64, "rz_g": pl.Float64})
    return h.sort("week").group_by("player_id").agg(
        pl.col("team").last(), pl.col("week").n_unique().alias("g"),
        (pl.col("rush") == 0).sum().alias("tgt"), pl.col("rush").sum().alias("car"), pl.col("rz").sum().alias("rz"),
    ).with_columns((pl.col("tgt") / pl.col("g")).alias("tgt_g"), (pl.col("car") / pl.col("g")).alias("car_g"),
                   (pl.col("rz") / pl.col("g")).alias("rz_g")).select(["player_id", "team", "tgt_g", "car_g", "rz_g"])


def absence_rows(tch: pl.DataFrame, here: pl.DataFrame, gone: pl.DataFrame, w: int) -> pl.DataFrame:
    """The four absence terms for every man in `here` (player_id, team, position: who plays week w) whose club is missing a
    regular in `gone` (player_id, team, position). A regular: REG_TGT targets or REG_CAR carries a game over the window."""
    out_schema = {"player_id": pl.Utf8, **{c: pl.Float64 for c in ABS}}
    prof, use = profiles(tch, w), usage(tch, w)
    if prof.height == 0 or gone.height == 0:
        return pl.DataFrame(schema={**out_schema, "fill_in_for": pl.Utf8})
    g = (gone.filter(pl.col("position").is_in(POS)).select(["player_id", "team", "position"])
             .join(use.drop("team"), on="player_id", how="inner")
             .filter((pl.col("tgt_g") >= REG_TGT) | (pl.col("car_g") >= REG_CAR))
             .join(prof, on="player_id", how="inner"))
    m = (here.filter(pl.col("position").is_in(POS)).select(["player_id", "team", "position"]).unique("player_id")
             .join(prof, on="player_id", how="inner").join(use.select(["player_id", "tgt_g", "car_g"]), on="player_id", how="left")
             .with_columns(pl.col("tgt_g").fill_null(0.0), pl.col("car_g").fill_null(0.0)))
    rows = []
    for team in g["team"].unique().to_list():
        mates = m.filter(pl.col("team") == team)
        if mates.height == 0:
            continue
        M = mates.select(PROFILE).to_numpy()
        for x in g.filter(pl.col("team") == team).iter_rows(named=True):
            v = np.array([x[c] for c in PROFILE])
            sim = np.clip(M @ v / (np.linalg.norm(M, axis=1) * np.linalg.norm(v) + 1e-9), 0.0, None)
            same = mates.filter(pl.col("position") == x["position"])
            key = "car_g" if x["position"] == "RB" else "tgt_g"
            nxt = same.sort([key, "player_id"], descending=[True, False]).head(1)["player_id"].to_list()
            for pid, s in zip(mates["player_id"].to_list(), sim):
                n = 1.0 if nxt and pid == nxt[0] else 0.0
                rows.append({"player_id": pid, "sub_sim": float(s), "sub_next": n, "sub_inherit_rz": float(s) * x["rz_g"],
                             "next_inherit_rz": n * x["rz_g"], "fill_in_for": x["player_id"] if n else None})
    if not rows:
        return pl.DataFrame(schema={**out_schema, "fill_in_for": pl.Utf8})
    # fill_in_for: the absent regular he is next man up for (his position's top remaining man by usage); null when none.
    return pl.DataFrame(rows, schema_overrides={"fill_in_for": pl.Utf8}).group_by("player_id").agg(
        [pl.col(c).max() for c in ABS] + [pl.col("fill_in_for").drop_nulls().first()])


def last_game(tch: pl.DataFrame, w: int) -> pl.DataFrame:
    """(player_id, team): the men who touched the ball in their club's last game before week w -- the live side of
    train_absence's "a row in his club's previous game". A man listed out who is missing from it has sat before: not absent."""
    h = tch.filter(pl.col("week") < w)
    if h.height == 0:
        return pl.DataFrame(schema={"player_id": pl.Utf8, "team": pl.Utf8})
    lw = h.group_by("team").agg(pl.col("week").max().alias("lw"))
    return (h.join(lw, on="team").filter(pl.col("week") == pl.col("lw"))
             .select(["player_id", "team"]).unique())


# ── the number ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _z(model: dict, d: pl.DataFrame) -> np.ndarray:
    cols = []
    for n in model["features"]:
        if n in ("QB", "RB", "WR", "TE"):
            cols.append((d["position"] == n).cast(pl.Float64).to_numpy())
        else:
            cols.append(d[n].cast(pl.Float64).fill_null(0.0).to_numpy() if n in d.columns else np.zeros(d.height))
    X = np.column_stack(cols)
    return ((X - np.array(model["mu"])) / np.array(model["sd"])) @ np.array(model["weights"]) + model["intercept"]


def one_pct(model: dict, d: pl.DataFrame) -> pl.DataFrame:
    """d: one week's pool with `v2` (TD score), the model's features and the absence terms. Adds `td_pct`."""
    from statistics import NormalDist
    d = d.with_columns(pl.Series("_z", _z(model, d)))
    d = d.with_columns(((pl.col("v2").rank("average") / pl.len()) * model["mix"]
                        + (pl.col("_z").rank("average") / pl.len()) * (1 - model["mix"])).alias("_blend"))
    d = d.with_columns(((pl.col("_blend").rank("average") - 0.5) / pl.len()).alias("_r"))
    inv = NormalDist().inv_cdf
    d = d.with_columns(pl.Series("_q", [inv(min(max(v, 1e-6), 1 - 1e-6)) for v in d["_r"].to_list()], dtype=pl.Float64))
    c = model["platt"]
    return d.with_columns((1 / (1 + (-(c["a"] + c["b_rank"] * pl.col("_r") + c["b_stretch"] * pl.col("_q"))).exp())).round(4)
                          .alias("td_pct")).drop(["_z", "_blend", "_r", "_q"])


def pool_filter(d: pl.DataFrame) -> pl.DataFrame:
    """The population the number was fit and calibrated on: RB/WR/TE with 3+ trailing games (carryover counts)."""
    d = d.filter(pl.col("position").is_in(POS))
    return d.filter(pl.col("f_gp").fill_null(0) >= 3) if "f_gp" in d.columns else d


def score_week(tbl: pl.DataFrame, v2: dict, season: int, week: int, out_ids: set, pbp: pl.DataFrame | None = None,
               positions: dict | None = None) -> dict:
    """{player_id: td_pct} for the week about to be played. `v2` = {player_id: TD score}; `out_ids` = gsis ids the injury report
    lists OUT / IR / SUSP / PUP / NFI / Doubtful. `positions` = {player_id: position} for absent men not in tbl."""
    model = json.loads(MODEL.read_text())
    if pbp is None:
        import nflreadpy as nfl
        pbp = nfl.load_pbp(seasons=[season]).filter(pl.col("season_type") == "REG")
    tch = touches(pbp)
    d = pool_filter(tbl).filter(~pl.col("player_id").is_in(list(out_ids)))
    d = d.with_columns(pl.col("player_id").replace_strict(v2, default=None, return_dtype=pl.Float64).alias("v2")).filter(pl.col("v2").is_not_null())
    if d.height == 0:
        return {}
    use = usage(tch, week)
    pos = dict(positions or {})
    if not pos:
        # A man listed out is usually NOT in tbl (the slate drops him), so his position comes from the season's roster.
        try:
            import nflreadpy as nfl
            ro = nfl.load_rosters(seasons=[season]).select(["gsis_id", "position"]).drop_nulls()
            pos = dict(zip(ro["gsis_id"].to_list(), ro["position"].to_list()))
        except Exception as exc:  # noqa: BLE001
            print(f"  td_pct: roster positions unavailable ({type(exc).__name__}: {exc}); fill-in boost only for men in the slate")
    pos.update({r["player_id"]: r["position"] for r in tbl.select(["player_id", "position"]).iter_rows(named=True)})
    gone = use.filter(pl.col("player_id").is_in(list(out_ids))).with_columns(
        pl.col("player_id").replace_strict(pos, default=None, return_dtype=pl.Utf8).alias("position")).filter(pl.col("position").is_not_null())
    if FIRST_MISS:
        gone = gone.join(last_game(tch, week), on=["player_id", "team"], how="semi")
    here = d.select(["player_id", "team", "position"])
    ab = absence_rows(tch, here, gone.select(["player_id", "team", "position"]), week)
    d = d.join(ab.drop("fill_in_for", strict=False), on="player_id", how="left").with_columns([pl.col(c).fill_null(0.0) for c in ABS])
    d = one_pct(model, d)
    return dict(zip(d["player_id"].to_list(), d["td_pct"].to_list()))


# ── fitting ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def train_absence(cache: str, s: int, table: pl.DataFrame) -> pl.DataFrame:
    """Training-time absence: a regular who has a row in his club's previous game and none this week."""
    p = Path(cache) / f"pbp_{s}.parquet"
    if p.exists():
        pbp = pl.read_parquet(p)
    else:
        import nflreadpy as nfl
        pbp = nfl.load_pbp(seasons=[s]).filter(pl.col("season_type") == "REG")
    tch = touches(pbp)
    t = table.select(["player_id", "team", "week", "position"]).with_columns(pl.col("week").cast(pl.Int32))
    out = []
    for w in sorted(t["week"].unique().to_list()):
        here = t.filter(pl.col("week") == w)
        prev = t.filter(pl.col("week") < w)
        if prev.height == 0:
            continue
        last = prev.join(prev.group_by("team").agg(pl.col("week").max().alias("lw")), on="team").filter(pl.col("week") == pl.col("lw"))
        gone = last.join(here.select(["player_id", "team"]), on=["player_id", "team"], how="anti")
        ab = absence_rows(tch, here, gone, w)
        if ab.height:
            out.append(ab.with_columns(pl.lit(w).cast(pl.Int32).alias("week")))
    return pl.concat(out) if out else pl.DataFrame(schema={"player_id": pl.Utf8, **{c: pl.Float64 for c in ABS}, "fill_in_for": pl.Utf8, "week": pl.Int32})


def main():
    import nfl_tuned_td as T
    from nfl_td_v3_backtest import _prep, _score, _auc, VARIANTS
    from tune_models import fit_logistic
    ap = argparse.ArgumentParser(); ap.add_argument("--cache", default=str(Path.home() / ".cache/dash_nfl")); ap.add_argument("--save", action="store_true")
    ap.add_argument("--backfill", default=None, help="write an out-of-sample td_pct JSONL for 2026 (weights 2023-25, calibration 2025 only)")
    a = ap.parse_args()
    base = list(T.FEATS[:16]); feats = base + ABS + list(T.POSD)
    D = {}
    for s in (2023, 2024, 2025, 2026):
        tb = T.table(s, a.cache)
        d = pool_filter(_prep(tb)).with_columns(pl.col("week").cast(pl.Int32))
        d = d.join(train_absence(a.cache, s, tb), on=["week", "player_id"], how="left").with_columns([pl.col(c).fill_null(0.0) for c in ABS])
        # A week nflverse has only part of yet (Thursday's game in before Sunday's) is not a week: it would fit and calibrate on a
        # handful of clubs. Weeks under 60% of the season's median row count are left out.
        cnt = d.group_by("week").len()
        med = float(cnt["len"].median() or 0)
        d = d.filter(pl.col("week").is_in(cnt.filter(pl.col("len") >= 0.6 * med)["week"].to_list()))
        D[s] = _score(d, VARIANTS["v2 (published)"]).rename({"score": "v2"})

    def fit(rows):
        T.FEATS[:] = base + ABS
        X = T.matrix(rows); mu, sd = X.mean(0), X.std(0) + 1e-9
        w = fit_logistic((X - mu) / sd, rows["hit"].to_numpy().astype(float), l2=20.0)
        T.FEATS[:] = base
        return {"features": feats, "mu": mu.tolist(), "sd": sd.tolist(), "intercept": float(w[0]), "weights": w[1:].tolist(), "mix": MIX}

    # The calibrator is fit on held-out rows only: 2025 predicted by weights fit on 2023-24, and 2026 weeks 4+ by weights fit on
    # 2023-25, each ranked inside its own week. Then it is applied unchanged to the production weights (fit on everything).
    def held(trs, rows):
        m = fit(pl.concat([D[x] for x in trs], how="diagonal_relaxed"))
        out = []
        for _, g in rows.group_by("week"):
            gz = g.with_columns(pl.Series("_z", _z(m, g)))
            gz = gz.with_columns(((pl.col("v2").rank("average") / pl.len()) * MIX + (pl.col("_z").rank("average") / pl.len()) * (1 - MIX)).alias("_b"))
            gz = gz.with_columns(((pl.col("_b").rank("average") - 0.5) / pl.len()).alias("_r"))
            out.append(gz)
        return m, pl.concat(out)
    from statistics import NormalDist
    inv = NormalDist().inv_cdf
    _, h25 = held((2023, 2024), D[2025])
    hold, h26 = held((2023, 2024, 2025), D[2026].filter(pl.col("week") >= 4))
    cal = pl.concat([h25, h26], how="diagonal_relaxed")
    q = np.array([inv(min(max(v, 1e-6), 1 - 1e-6)) for v in cal["_r"].to_list()])
    ab = fit_logistic(np.column_stack([cal["_r"].to_numpy(), q]), cal["hit"].to_numpy().astype(float), l2=0.01)
    platt = {"a": float(ab[0]), "b_rank": float(ab[1]), "b_stretch": float(ab[2])}
    hold["platt"] = platt
    chk = pl.concat([one_pct(hold, g.drop(["_z", "_b", "_r"])) for _, g in h26.group_by("week")])
    p = chk["td_pct"].to_numpy(); y = chk["hit"].to_numpy().astype(float); o = np.argsort(p); k = len(o) // 10
    print(f"2026 weeks 4-{h26['week'].max()} held out: {chk.height} player-weeks, AUC {_auc(chk.with_columns(pl.col('td_pct').alias('score'))):.4f}, "
          f"said {100 * p.mean():.1f}% / happened {100 * y.mean():.1f}%, highest {100 * p.max():.1f}%")
    print("  by tenth (said>happened): " + " ".join(f"{100 * p[o[i * k:(i + 1) * k if i < 9 else None]].mean():.0f}>{100 * y[o[i * k:(i + 1) * k if i < 9 else None]].mean():.0f}" for i in range(10)))
    for kk in (1, 5, 15):
        top = pl.concat([g.sort(["td_pct", "player_id"], descending=[True, False]).head(kk) for _, g in chk.group_by("week")])
        print(f"  top-{kk} a week: said {100 * top['td_pct'].mean():.0f}% scored {100 * top['hit'].mean():.0f}%")
    prod = fit(pl.concat([D[x] for x in (2023, 2024, 2025, 2026)], how="diagonal_relaxed"))
    prod.update({"model_version": VERSION, "target": "anytime TD", "platt": platt,
                 "blend": f"week rank r of ({MIX} x week rank of TD score (nfl_td_v2) + {1 - MIX} x week rank of this logit); p = logistic(a + b_rank r + b_stretch normal_quantile(r))",
                 "fit_on": f"{sum(D[x].height for x in D)} player-weeks, 2023-26 (2026 through week {D[2026]['week'].max()})",
                 "platt_from": f"held out: 2025 (weights 2023-24) + 2026 weeks 4-{h26['week'].max()} (weights 2023-25)"})
    if a.save:
        MODEL.write_text(json.dumps(prod, indent=1)); print(f"  saved {MODEL}")
    if a.backfill:
        # OUT OF SAMPLE FOR PRICING (the gates thread measures td_pct against stored closing prices): weights from 2023-25 and a
        # calibrator fit on 2025 ALONE, so no 2026 result touched either. Rows are the men who PLAYED (the play-by-play table),
        # and "absent" is a regular with no row -- the live number reads the ESPN OUT list instead.
        q25 = np.array([inv(min(max(v, 1e-6), 1 - 1e-6)) for v in h25["_r"].to_list()])
        c25 = fit_logistic(np.column_stack([h25["_r"].to_numpy(), q25]), h25["hit"].to_numpy().astype(float), l2=0.01)
        hold["platt"] = {"a": float(c25[0]), "b_rank": float(c25[1]), "b_stretch": float(c25[2])}
        allw = D[2026]
        bf = pl.concat([one_pct(hold, g) for _, g in allw.group_by("week")]).sort(["week", "td_pct"], descending=[False, True])
        with open(a.backfill, "w") as fh:
            for r in bf.select(["week", "player_id", "td_pct", "fill_in_for", "hit"]).iter_rows(named=True):
                row = {"season": 2026, "week": int(r["week"]), "gsis_id": r["player_id"], "td_pct": r["td_pct"]}
                if r["fill_in_for"]:
                    row["fill_in_for"] = r["fill_in_for"]
                fh.write(json.dumps(row) + "\n")
        y = bf["hit"].to_numpy().astype(float); p = bf["td_pct"].to_numpy()
        print(f"  backfill {a.backfill}: {bf.height} rows, weeks {bf['week'].min()}-{bf['week'].max()}, "
              f"{bf['fill_in_for'].is_not_null().sum()} fill-ins; said {100 * p.mean():.1f}% / scored {100 * y.mean():.1f}%")


if __name__ == "__main__":
    main()
