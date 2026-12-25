"""mlb_hr_v6 / mlb_pickmap_v4 / hr_overlay_v3 / mlb_moneyline_v2 (2026-12-15, the MLB model audit).

Six holes, each held here on TEST data (invented players, invented numbers):
  1. the board's HR leg was the RAW season HR count, and TOP/HR's tier-1 pool
     needed 15 PA this season -> a rate shrunk toward his own prior season, and
     a real prior season (200+ PA) admits him;
  2. season_power / the TOP ISO floor shrank a returning star toward LEAGUE by
     this season's PA -> toward HIS OWN prior season when he has a real one;
  3. pitcher_damage read raw HR/9, FIP, wOBA with no innings guard -> shrunk by
     innings toward his prior season, else league; unknown innings = raw;
  4. the BvP window was clamped to this season -> the 730 days it says;
  5. the moneyline read the starter's raw FIP -> the innings-shrunk one;
  6. hr_tiers' power tier passed a 15-PA fluke -> the shrunk ISO.
Run as a script (prints N/N checks) or under pytest.
"""
import dataclasses
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bots"))
import pandas as pd  # noqa: E402

import bots.mlb_dashboard as md  # noqa: E402
from bots import hr_tiers, moneyline_bot  # noqa: E402
from bots.model_registry import MODEL_VERSIONS  # noqa: E402

CHECKS = []


def check(cond, msg):
    CHECKS.append(bool(cond))
    if not cond:
        print("FAIL", msg)


def close(a, b, tol=1e-3):
    return a is not None and abs(a - b) <= tol


def mk(**over) -> md.HitterRecord:
    kw = {}
    for f in dataclasses.fields(md.HitterRecord):
        if f.default is not dataclasses.MISSING:
            kw[f.name] = f.default
        elif f.default_factory is not dataclasses.MISSING:  # type: ignore[attr-defined]
            kw[f.name] = f.default_factory()  # type: ignore[misc]
        else:
            t = str(f.type)
            kw[f.name] = 0 if "int" in t else (0.0 if "float" in t else ("" if "str" in t else None))
    kw.update(over)
    return md.HitterRecord(**kw)


def hitter(pid, name, **over):
    base = dict(player_id=pid, name=name, team="TST", opponent="OPP", game_pk=7001, bats="R",
                lineup_spot=3, season_avg=0.260, season_slg=0.450, season_iso=0.190,
                season_hr=10, season_pa=300, pitcher_throws="R", pitcher_hr9=1.10,
                pitcher_whip=1.25, pitcher_era=4.00, season_avg_ev=90.0)
    base.update(over)
    return mk(**base)


# ── the shrink itself ────────────────────────────────────────────────────────
def test_shrink_to_prior_math():
    L = md.LEAGUE_ISO
    # no prior = exactly the old league shrink (a rookie keeps the league target)
    check(close(md.shrink_to_prior(0.300, 100, None, 0, L), md.shrink_to_league(0.300, 100, L)),
          "no prior read = shrink_to_league")
    check(close(md.shrink_to_prior(0.300, 100, 0.280, 150, L), md.shrink_to_league(0.300, 100, L)),
          "a prior under PRIOR_MIN_PA (150 PA) is ignored")
    # the worked example in the docstring: 100 PA at .180, prior 600 PA at .280
    target = (600 * 0.280 + 150 * L) / 750
    check(close(md.prior_target(0.280, 600, L), target), "prior target = prior shrunk by its own sample")
    check(close(md.shrink_to_prior(0.180, 100, 0.280, 600, L), (100 * 0.180 + 150 * target) / 250),
          "returning star: .226, not the league pull's .168")
    check(md.shrink_to_prior(0.180, 100, 0.280, 600, L) > md.shrink_to_league(0.180, 100, L) + 0.05,
          "the prior lifts a returning star well above the league pull")
    # a real zero is a real prior (0 HR in 250 PA), not "no prior"
    check(close(md.prior_target(0.0, 250, md.LEAGUE_HR_PER_PA), (150 * md.LEAGUE_HR_PER_PA) / 400),
          "a 0.0 prior on 250 PA is kept")
    for fn in (md.prior_target, md.shrink_to_prior, md.hitter_power_shrunk, md.pitcher_rates_shrunk):
        check(fn in md._HR_CONFIG_FORMULA_FUNCS, f"{fn.__name__} is config_hash-covered")


# ── 1. the board's HR leg is a rate ──────────────────────────────────────────
def test_board_hr_leg_is_a_shrunk_rate():
    # TEST: "Star Returning" missed four weeks: 6 HR in 100 PA, 36 HR in 600 PA last year.
    # "Regular Healthy": 25 HR in 450 PA, a 22-HR / 550-PA prior. Everyone else equal.
    star = hitter(1, "Star Returning", season_hr=6, season_pa=100,
                  prior_pa=600, prior_hr_per_pa=0.060, prior_iso=0.280, prior_slg=0.540)
    reg = hitter(2, "Regular Healthy", season_hr=25, season_pa=450,
                 prior_pa=550, prior_hr_per_pa=0.040, prior_iso=0.210, prior_slg=0.460)
    s_rate = md.hitter_power_shrunk(star)["hr_per_pa"]
    r_rate = md.hitter_power_shrunk(reg)["hr_per_pa"]
    check(s_rate > r_rate, f"star's shrunk HR rate {s_rate:.4f} beats the regular's {r_rate:.4f}")
    check(star.season_hr < reg.season_hr, "(and the raw count would have ranked him below)")
    # through the real board: same hr_score and EV, the HR leg decides
    fill = [hitter(10 + i, f"Filler {i}", season_hr=8 + i, season_pa=320, hr_score=30.0 + i)
            for i in range(6)]
    for r in (star, reg):
        r.hr_score = 50.0
    # star and regular tie on hr_score and EV; the slate's stable sort gives
    # the later row the higher place on a tie, so both rules below see the
    # same tie handling and only the HR leg differs.
    rows = [reg, star] + fill

    def board(leg):
        n = len(rows)
        def pct(key):
            order = sorted(rows, key=lambda r: md.safe_float(getattr(r, key, 0.0), 0.0))
            return {id(r): (i + 1) / n for i, r in enumerate(order)}
        prs = [pct(k) for k in ("hr_score", leg, "season_avg_ev")]
        return {r.player_id: 100.0 * sum(p[id(r)] for p in prs) / 3.0 for r in rows}

    old_rule = board("season_hr")
    check(old_rule[1] < old_rule[2], "under the raw count the star sat below the regular")
    try:
        md.build_top10_alt_board(rows)
    except Exception:
        pass   # the board's later sections need fields a test row lacks; board order is stamped first
    check(star.hr_rate_shrunk > 0 and reg.hr_rate_shrunk > 0, "the board stamps hr_rate_shrunk")
    check(star.board_score > reg.board_score,
          f"star outranks the regular on the board ({star.board_score} vs {reg.board_score})")
    check(star.board_rank < reg.board_rank, "and holds the higher board rank")


def test_pa_floor_admits_a_real_prior():
    # opening-day IL: 6 PA this season, 580 PA last year; a no-prior 8-PA call-up
    est = hitter(1, "Established Off IL", season_pa=6, season_hr=1, prior_pa=580,
                 prior_hr_per_pa=0.055, prior_iso=0.260, board_score=95.0, hr_score=55.0)
    callup = hitter(2, "No-Prior Callup", season_pa=8, season_hr=2, board_score=99.0, hr_score=60.0)
    vet = hitter(3, "Veteran", season_pa=400, board_score=80.0, hr_score=45.0)
    other = hitter(4, "Other", season_pa=380, board_score=70.0, hr_score=40.0)
    top, hr = md._top_and_hr_slots([callup, est, vet, other])
    check(top.player_id == 1, "a man with a real prior season is in TOP's pool under 15 PA")
    check(2 not in (top.player_id, hr.player_id), "a no-prior 8-PA man is still held out")
    check(hr.player_id == 3, "HR goes to the next eligible board man")


# ── 2. season_power shrinks toward his own prior ─────────────────────────────
def test_season_power_uses_his_prior():
    kw = dict(season_hr=4, season_pa=90, season_iso=0.170, season_slg=0.420)
    with_prior = hitter(1, "Star Returning", prior_pa=620, prior_hr_per_pa=0.062,
                        prior_iso=0.290, prior_slg=0.560, **kw)
    no_prior = hitter(2, "Same Line No Prior", **kw)
    md.apply_model_v2_layers(with_prior)
    md.apply_model_v2_layers(no_prior)
    sp_w = with_prior.hr_shape_components["season_power_baseline"]
    sp_n = no_prior.hr_shape_components["season_power_baseline"]
    check(sp_w > sp_n + 5, f"season_power with his prior {sp_w} vs league pull {sp_n}")
    check(with_prior.season_iso_shrunk > no_prior.season_iso_shrunk, "season_iso_shrunk follows the prior")
    check(close(no_prior.season_iso_shrunk, md.shrink_to_league(0.170, 90, md.LEAGUE_ISO), 1e-4),
          "no prior: the published shrunk ISO is the old league shrink")
    check(with_prior.hr_score > no_prior.hr_score, "the returning star's hr_score is higher")


# ── 3. the pitcher's rates are shrunk by innings ─────────────────────────────
def test_pitcher_rates_shrink_by_innings():
    # TEST arm "Back From TJ": first start, 4 IP, 2 HR (HR/9 4.50, FIP 9.10, wOBA .460);
    # last year 170 IP at HR/9 0.90, FIP 3.40, wOBA .290.
    h = hitter(1, "Bat", pitcher_hr9=4.50, pitcher_fip=9.10, pitcher_woba_against=0.460,
               pitcher_ip=4.0, pitcher_prior_ip=170.0, pitcher_prior_hr9=0.90,
               pitcher_prior_fip=3.40, pitcher_prior_woba=0.290)
    out = md.pitcher_rates_shrunk(h)
    tgt = (170 * 0.90 + 60 * md.LEAGUE_HR9) / 230
    check(close(out["hr9"], (4 * 4.50 + 60 * tgt) / 64), f"HR/9 4.50 over 4 IP -> {out['hr9']:.2f}")
    check(out["hr9"] < 1.4, "a 4-IP blowup no longer maxes the HR/9 term (ceiling 2.00)")
    check(out["fip"] < 4.5 and out["woba"] < 0.33, "FIP and wOBA pulled to his record too")
    check(h.pitcher_hr9_shrunk == round(out["hr9"], 3), "the shrunk rates are stamped on the row")
    # 0 IP: his own record, not the 1.10 default (nor the 0.000 wOBA an empty line computes)
    z = hitter(2, "Bat", pitcher_hr9=1.10, pitcher_fip=4.00, pitcher_woba_against=0.0,
               pitcher_ip=0.0, pitcher_prior_ip=170.0, pitcher_prior_hr9=0.90,
               pitcher_prior_fip=3.40, pitcher_prior_woba=0.290)
    oz = md.pitcher_rates_shrunk(z)
    check(close(oz["hr9"], tgt), "0 IP = his prior target")
    check(oz["woba"] > 0.28, "0 IP: the empty line's wOBA 0.000 is not read as elite")
    # no prior, 0 IP: league
    n = hitter(3, "Bat", pitcher_ip=0.0, pitcher_woba_against=0.0)
    check(close(md.pitcher_rates_shrunk(n)["hr9"], md.LEAGUE_HR9), "0 IP, no prior = league")
    # unknown innings (a failed read, an old row): raw, exactly as before
    u = hitter(4, "Bat", pitcher_hr9=4.50, pitcher_fip=9.10, pitcher_woba_against=0.460)
    ou = md.pitcher_rates_shrunk(u)
    check(ou["hr9"] == 4.50 and ou["fip"] == 9.10, "pitcher_ip None = raw rates (unknown is never zero)")
    # through the scorer: the shrunk arm is less of a target than the raw blowup
    a = hitter(5, "Bat A", pitcher_hr9=4.50, pitcher_fip=9.10, pitcher_woba_against=0.460,
               pitcher_ip=4.0, pitcher_prior_ip=170.0, pitcher_prior_hr9=0.90,
               pitcher_prior_fip=3.40, pitcher_prior_woba=0.290)
    b = hitter(6, "Bat B", pitcher_hr9=4.50, pitcher_fip=9.10, pitcher_woba_against=0.460)
    md.apply_model_v2_layers(a)
    md.apply_model_v2_layers(b)
    check(a.hr_shape_components["pitcher_hr_damage"] < b.hr_shape_components["pitcher_hr_damage"],
          "pitcher_damage is lower once the 4-IP line is shrunk")


def test_prior_stat_parsers():
    traded = {"stats": [{"splits": [
        {"team": {"id": 1}, "stat": {"plateAppearances": 200, "avg": ".250", "slg": ".400", "homeRuns": 6}},
        {"team": {"id": 2}, "stat": {"plateAppearances": 300, "avg": ".270", "slg": ".500", "homeRuns": 14}},
        {"stat": {"plateAppearances": 500, "avg": ".262", "slg": ".460", "homeRuns": 20}},
    ]}]}
    tot = md._season_total_stat(traded)
    check(tot.get("plateAppearances") == 500, "a traded man's season total is the team-less split")
    p = md.prior_hitting_from_stat(tot)
    check(p["pa"] == 500 and close(p["iso"], 0.198) and close(p["hr_per_pa"], 0.04, 1e-5), "prior hitting parse")
    check(md.prior_hitting_from_stat({})["iso"] is None, "no prior line = None rates, never zeros")
    pp = md.prior_pitching_from_stat({"inningsPitched": "170.1", "homeRuns": 17, "homeRunsPer9": "0.90",
                                      "baseOnBalls": 45, "strikeOuts": 180, "hitBatsmen": 5,
                                      "atBats": 620, "hits": 140, "doubles": 25, "triples": 2})
    check(close(pp["ip"], 170.3, 0.05) and close(pp["hr9"], 0.90) and pp["fip"] > 0, "prior pitching parse")
    check(md.prior_pitching_from_stat({})["hr9"] is None, "no prior innings = None")


# ── 4. the BvP window is 730 days ────────────────────────────────────────────
class FakeDB:
    def __init__(self):
        self.d = {}

    def get(self, key, max_age_days=None):
        return self.d.get(key)

    def set(self, key, val):
        self.d[key] = val


def test_bvp_reads_730_days():
    end = md.SEASON_START + dt.timedelta(days=40)
    pitcher = 555

    def fake_statcast(start, stop, batter):
        if stop < md.SEASON_START.isoformat():       # the prior-window pull
            day = (md.SEASON_START - dt.timedelta(days=200)).isoformat()
            old = (md.SEASON_START - dt.timedelta(days=900)).isoformat()   # outside 730 days of `end`
            return pd.DataFrame([
                {"game_date": day, "pitcher": pitcher, "events": "home_run", "type": "X", "launch_speed": 105.0, "launch_angle": 28.0},
                {"game_date": day, "pitcher": pitcher, "events": "single", "type": "X", "launch_speed": 96.0, "launch_angle": 10.0},
                {"game_date": day, "pitcher": pitcher, "events": "strikeout", "type": "S", "launch_speed": None, "launch_angle": None},
                {"game_date": old, "pitcher": pitcher, "events": "home_run", "type": "X", "launch_speed": 104.0, "launch_angle": 27.0},
                {"game_date": day, "pitcher": 999, "events": "double", "type": "X", "launch_speed": 100.0, "launch_angle": 20.0},
            ])
        check(start >= md.SEASON_START.isoformat(), "the daily pull stays the season (no 2-year pull a day)")
        return pd.DataFrame([
            {"game_date": end.isoformat(), "pitcher": pitcher, "events": "walk", "type": "B", "launch_speed": None, "launch_angle": None},
            {"game_date": end.isoformat(), "pitcher": pitcher, "events": None, "type": "S", "launch_speed": None, "launch_angle": None},
        ])

    saved = md.statcast_batter
    md.statcast_batter = fake_statcast
    try:
        db = FakeDB()
        out = md.build_batter_vs_pitcher_profile(db, 42, pitcher, end)
        check(out["pa"] == 4, f"season walk + last year's HR, single, K = 4 PA (got {out['pa']})")
        check(out["hr"] == 1, "the HR from 900 days back is outside the window")
        check(out["window"] == "730d", "the profile says which window it read")
        check(any(k.startswith("bvp_prior_rows_v1:") for k in db.d), "the prior window is cached once a season")
        # a failed prior pull: season only, and NOT cached as a full read
        def boom(start, stop, batter):
            if stop < md.SEASON_START.isoformat():
                raise RuntimeError("savant down")
            return fake_statcast(start, stop, batter)
        md.statcast_batter = boom
        db2 = FakeDB()
        out2 = md.build_batter_vs_pitcher_profile(db2, 43, pitcher, end)
        check(out2["pa"] == 1 and out2["window"] == "season_only", "a failed prior pull falls back to the season")
        check(not any(k.startswith("bvp_v3_730d:") for k in db2.d), "a season-only read is not kept")
    finally:
        md.statcast_batter = saved


# ── 5. the moneyline reads the innings-shrunk FIP ────────────────────────────
def test_moneyline_starter_fip():
    v, src = moneyline_bot.starter_fip({"pitcher_fip_shrunk": 3.62, "pitcher_fip": 9.10, "pitcher_ip": 4})
    check(v == 3.62 and src == "fip_shrunk", "the scoring bot's shrunk FIP is read first")
    v, src = moneyline_bot.starter_fip({"pitcher_fip": 9.10, "pitcher_ip": 4})
    check(src == "fip_ip_shrunk" and close(v, (4 * 9.10 + 60 * 4.10) / 64), "old slate: shrunk by innings here")
    v, src = moneyline_bot.starter_fip({"pitcher_fip": 3.9})
    check(v == 3.9 and src == "fip", "no innings on the row: the raw FIP, as before")
    v, src = moneyline_bot.starter_fip({"pitcher_era": 4.5})
    check(v == 4.5 and src == "era", "ERA when there is no FIP")
    check(moneyline_bot.starter_fip({}) == (None, ""), "nothing = no starter")
    check(moneyline_bot.MODEL_VERSION == "mlb_moneyline_v2", "the moneyline names its model")


# ── 6. the overlay's power tier reads the shrunk ISO ─────────────────────────
def test_overlay_power_reads_shrunk_iso():
    core = {"l25pa_air_rate": 0.60, "recent_ev": 91.0, "hrw_score": 70}
    fluke = hr_tiers.build_hr_overlay(dict(core, season_iso=0.500, season_pa=15))
    check("power_overlay" not in fluke["qualified_tiers"], "a 15-PA ISO .500 fluke is not power")
    real = hr_tiers.build_hr_overlay(dict(core, season_iso=0.280, season_pa=600))
    check("power_overlay" in real["qualified_tiers"], "a 600-PA ISO .280 bat is power")
    star = hr_tiers.build_hr_overlay(dict(core, season_iso=0.170, season_pa=90, season_iso_shrunk=0.241))
    check("power_overlay" in star["qualified_tiers"], "the published shrunk ISO (his prior) is read first")
    check(star["version"] == "hr_overlay_v3", "overlay version bumped")


def test_versions_bumped():
    check(MODEL_VERSIONS["hr"] == "mlb_hr_v7", "hr is mlb_hr_v7 (v6 was this audit's; v7 is the 2026-12-25 park directions)")
    check(MODEL_VERSIONS["picks"] == "mlb_pickmap_v4", "picks -> mlb_pickmap_v4")
    check(MODEL_VERSIONS["hr_matchup"] == "mlb_hr_v5", "hr_matchup untouched")


TESTS = [test_shrink_to_prior_math, test_board_hr_leg_is_a_shrunk_rate, test_pa_floor_admits_a_real_prior,
         test_season_power_uses_his_prior, test_pitcher_rates_shrink_by_innings, test_prior_stat_parsers,
         test_bvp_reads_730_days, test_moneyline_starter_fip, test_overlay_power_reads_shrunk_iso,
         test_versions_bumped]


def test_all_checks_pass():
    CHECKS.clear()
    for t in TESTS:
        t()
    assert CHECKS and all(CHECKS), f"{CHECKS.count(False)} check(s) failed"


if __name__ == "__main__":
    for t in TESTS:
        t()
    print(f"{sum(CHECKS)}/{len(CHECKS)} checks passed")
    sys.exit(0 if CHECKS and all(CHECKS) else 1)
