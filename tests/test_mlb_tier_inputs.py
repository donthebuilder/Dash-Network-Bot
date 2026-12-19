"""BASEBALL'S TIER INPUTS (bots/mlb_tier_inputs.py) proved on a TEST season, every expected number written out by hand (2026-12-19).

The test world: season 2027; last season 2026 (the priors); 2025 only feeds the since-2024 power and pitch-type tables. Every name and id is TEST data.
  hitter A (id 10, team 1 AAA) and B (id 11, team 2 BBB); pitchers P (id 50, BBB's starter) and Q (id 51, AAA's starter); venue 900.
  2025: A has 10 batted balls, 1 HR (game 11).
  2026 (regular season, games 1 and 2, 12 HR in all): A 200 batted balls vs P, all fastballs (FF), stand R, 10 HR, 80 hard-hit, 90 ground balls;
        B 40 vs P, FF, stand L, 2 HR, 16 hard-hit, 10 ground balls. Game 1 holds 8 of the HR, game 2 holds 4. One more A ball in a spring-training game
        (pk 999, a HR) that must count for nothing.
  last season's totals: A 500 AB 150 H 560 PA 112 K; B 100 AB 25 H 120 PA 30 K; P 600 BF 120 H 150 K; Q 400 BF 80 H 60 K.
  2027-04-01, game 101 (venue 900, AAA home): A 5 PA 4 AB 2 H 1 K 1 HR 1 R; B 4 PA 4 AB 1 H 2 K; P 20 BF 6 H 5 K; Q 22 BF 7 H 3 K.
        10 batted balls A vs P: FF x6 (2 HR, 3 hard-hit), SL x4 (0 HR, 1 hard-hit), stand R, 2 ground balls.
"""
import copy
import gzip
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots"))
import mlb_tier_inputs as ti  # noqa: E402
import mlb_tiers as mt  # noqa: E402

TOL = 1e-12


def close(a, b):
    assert a is not None and abs(a - b) < TOL, (a, b)


def row(pk, b, p, stand, t, hr=0, hh=0, gb=0):
    return {"game_pk": pk, "batter_id": b, "pitcher_id": p, "stand": stand, "pitch_type": t, "is_hr": bool(hr), "is_hard_hit": bool(hh), "bb_type": "ground_ball" if gb else "fly_ball"}


def rows_2025():
    return [row(11, 10, 50, "R", "FF", hr=(i == 0)) for i in range(10)]


def rows_2026():
    out = []
    # A: 200 balls, 10 HR (8 in game 1, 2 in game 2), 80 hard-hit, 90 ground balls
    for i in range(200):
        out.append(row(1 if i < 100 else 2, 10, 50, "R", "FF", hr=(i < 8) or (100 <= i < 102), hh=(i % 5 < 2), gb=(i % 20 < 9)))
    for i in range(40):  # B: 40 balls, 2 HR (both game 2), 16 hard-hit, 10 ground balls
        out.append(row(2, 11, 50, "L", "FF", hr=(i < 2), hh=(i % 5 < 2), gb=(i < 10)))
    out.append(row(999, 10, 50, "R", "FF", hr=1, hh=1))   # spring training: not a regular-season game
    return out


def rows_day1():
    out = [row(101, 10, 50, "R", "FF", hr=(i < 2), hh=(i < 3), gb=(i < 2)) for i in range(6)]
    out += [row(101, 10, 50, "R", "SL", hr=0, hh=(i == 0), gb=0) for i in range(4)]
    return out


HIT25 = {"10": {"plateAppearances": 560, "atBats": 500, "hits": 150, "strikeOuts": 112}, "11": {"plateAppearances": 120, "atBats": 100, "hits": 25, "strikeOuts": 30}}
PIT25 = {"50": {"battersFaced": 600, "hits": 120, "strikeOuts": 150}, "51": {"battersFaced": 400, "hits": 80, "strikeOuts": 60}}
LG_AVG = (150 + 25) / (500 + 100)
LG_K = (112 + 30) / (560 + 120)
LG_PK = (150 + 60) / (600 + 400)
LG_PH = (120 + 80) / (600 + 400)
LGB_HR, LGB_HH, LGB_GB = 12 / 240, 96 / 240, 100 / 240


def box(pk, a_line, b_line, p_line, q_line):
    def bat(pid, bo, ln):
        return {"person": {"id": pid}, "battingOrder": str(bo), "stats": {"batting": {"plateAppearances": ln[0], "atBats": ln[1], "hits": ln[2], "strikeOuts": ln[3], "homeRuns": ln[4], "runs": ln[5]}}}

    def pit(pid, ln):
        return {"person": {"id": pid}, "stats": {"pitching": {"battersFaced": ln[0], "hits": ln[1], "strikeOuts": ln[2]}}}
    return {"teams": {"home": {"team": {"id": 1, "abbreviation": "AAA"}, "pitchers": [51], "players": {"ID10": bat(10, 200, a_line), "ID51": pit(51, q_line)}},
                      "away": {"team": {"id": 2, "abbreviation": "BBB"}, "pitchers": [50], "players": {"ID11": bat(11, 300, b_line), "ID50": pit(50, p_line)}}}}


def day1_box():
    return box(101, (5, 4, 2, 1, 1, 1), (4, 4, 1, 2, 0, 0), (20, 6, 5), (22, 7, 3))


def build_direct():
    """The state built by the pure functions, with no files."""
    st = ti.new_state(2027)
    pks = {2025: {11}, 2026: {1, 2}, 2027: {101}}
    ti.apply_bbe(st, rows_2025(), 2025, pks[2025])
    ti.apply_bbe(st, rows_2026(), 2026, pks[2026])
    ti.trim_decks(st)
    ti.finalize_prior(st, HIT25, PIT25, {"1": 900, "2": 900})
    s = ti.summarize_box(day1_box(), {"pk": 101, "date": "2027-04-01", "venue": 900, "home": 1, "away": 2})
    ti.advance_day(st, "2027-04-01", rows_day1(), [s], pks[2027])
    return st


A = {"pid": 10, "team": 1, "opp": 2, "spot": 2, "spid": 50, "venue": 900, "bats": "R", "p_throws": "R"}


def test_the_priors_are_last_seasons_numbers():
    st = build_direct()
    pr = st["prior"]
    close(pr["lgb"]["hr"], LGB_HR)
    close(pr["lgb"]["hh"], LGB_HH)
    close(pr["lgb"]["gb"], LGB_GB)
    close(pr["lg"]["avg"], LG_AVG)
    close(pr["lg"]["k"], LG_K)
    close(pr["lg"]["pk"], LG_PK)
    close(pr["lg"]["ph"], LG_PH)
    assert pr["bat_prev"]["10"] == [200, 80] and pr["pit_prev"]["50"] == [240, 100]
    assert pr["venue_prev"] == {"900": [2, 12]}, "two 2026 games at the venue, 8 + 4 home runs; spring training and 2025 are not in it"


def test_the_since_2024_tables_hold_every_regular_season_year_and_nothing_else():
    st = build_direct()
    # 10 (2025) + 200 (2026) + 10 (2027 day 1); the spring-training ball (pk 999) is not there
    assert st["bat"]["10"]["all"] == [220, 1 + 10 + 2]
    assert st["bat"]["10"]["pt"]["FF"] == [216, 13] and st["bat"]["10"]["pt"]["SL"] == [4, 0]
    assert st["bat"]["10"]["s"] == [10, 4]   # this season: 3 + 1 hard-hit


def test_every_input_of_a_hitter_by_hand():
    st = build_direct()
    x = ti.hitter_inputs_on(st, "2027-04-02", A)
    assert x["spot"] == 2
    o = (13 + 100 * LGB_HR) / (220 + 100)
    close(x["o_hr"], o)
    close(x["bl_hh"], (4 + 60 * (80 / 200)) / (10 + 60))                     # his last season has 200 batted balls: HIS .40, not the league
    close(x["b_avg"], (2 + 150 * (150 / 500)) / (4 + 150))                   # 500 AB last season: his .300
    close(x["b_k"], (1 + 100 * (112 / 560)) / (5 + 100))                     # 560 PA last season: his .20
    close(x["p_k"], (5 + 150 * (150 / 600)) / (20 + 150))
    close(x["p_h"], (6 + 150 * (120 / 600)) / (20 + 150))
    close(x["p_gb"], (2 + 150 * (100 / 240)) / (10 + 150))                   # 240 batted balls allowed last season: his .4167
    assert x["opp_rapg"] is None, "the opponent has played one game: unknown, never zero"
    assert x["park_pre"] is None, "1 game this season + 2 last season is under 30: unknown"
    # the matchup: P's last 250 to a right-side bat = 200 FF (A, 2026) + 10 FF (A, 2025) + 6 FF + 4 SL (day 1) = 220 balls
    assert x["mix_real"] is True
    w_ff, w_sl = 216 / 220, 4 / 220
    close(x["m_hr"], w_ff * ((13 + 50 * o) / (216 + 50)) + w_sl * ((0 + 50 * o) / (4 + 50)))


def test_a_new_hitter_is_pulled_to_the_league_and_nothing_is_zero():
    st = build_direct()
    x = ti.hitter_inputs_on(st, "2027-04-02", {"pid": 777, "team": 1, "opp": 2, "spot": 9, "spid": 50, "venue": 900, "bats": "L", "p_throws": "R"})
    close(x["o_hr"], LGB_HR)                       # no batted balls: exactly the league rate
    close(x["bl_hh"], LGB_HH)
    close(x["b_avg"], LG_AVG)
    close(x["b_k"], LG_K)
    # a left-side bat: P has only B's 40 balls to the left (the 2026 rows) = exactly the 40 needed, so the side's own mix is real
    assert x["mix_real"] is True
    close(x["m_hr"], 1.0 * ((0 + 50 * LGB_HR) / (0 + 50)))   # FF only, he has none on it: the 50-ball prior is his own power = the league rate


def test_a_starter_with_no_mix_gives_no_matchup_and_an_unknown_starter_gives_unknown_inputs():
    st = build_direct()
    x = ti.hitter_inputs_on(st, "2027-04-02", dict(A, spid=51))   # Q has thrown no batted balls to anyone we hold
    assert x["mix_real"] is False and x["m_hr"] is None
    close(x["p_k"], (3 + 150 * (60 / 400)) / (22 + 150))
    y = ti.hitter_inputs_on(st, "2027-04-02", dict(A, spid=None))
    assert y["p_k"] is None and y["p_h"] is None and y["p_gb"] is None and y["mix_real"] is False
    # and the rule never lets those unknowns pass
    z = dict(y, spot=1)
    assert mt.tier_in("HIT", z)[0] is None and mt.tier_in("TB", z)[0] is None


def test_a_switch_hitter_takes_the_side_that_faces_a_righty_from_the_left():
    st = build_direct()
    # S vs a right-hander bats left: P's 40 balls to the left side are exactly MIX_MIN -> side mix
    s = ti.hitter_inputs_on(st, "2027-04-02", dict(A, bats="S", p_throws="R"))
    assert s["mix_real"] is True
    # S vs a left-hander bats right (210+ balls) -> also real; and the two sides' mixes differ (the right side holds the SL)
    r = ti.hitter_inputs_on(st, "2027-04-02", dict(A, bats="S", p_throws="L"))
    assert r["mix_real"] is True and r["m_hr"] != s["m_hr"]
    assert ti.mix_of(st, "50", "L")[0] == {"FF": 1.0}
    assert set(ti.mix_of(st, "50", "R")[0]) == {"FF", "SL"}


def test_opp_runs_and_the_park_become_known_at_ten_and_thirty_games():
    st = build_direct()
    for i in range(9):   # nine more BBB-allowed games: AAA scores 2 in each; the venue gets 1 HR a game
        s = {"pk": 200 + i, "date": "2027-04-02", "venue": 900, "abbr": {}, "teams": {"1": {"bats": [{"pid": "10", "bo": 200, "PA": 4, "AB": 4, "H": 1, "R": 2, "HR": 1, "K": 0}], "pits": [], "R": 2, "starter": "51"},
                                                                                  "2": {"bats": [], "pits": [], "R": 0, "starter": "50"}}}
        ti.apply_box_day(st, [s])
    st["through"] = "2027-04-02"
    x = ti.hitter_inputs_on(st, "2027-04-03", A)
    # team 2 allowed 1 run in game 101 and 2 in each of nine games = 19 over 10 games
    close(x["opp_rapg"], 19 / 10)
    assert x["park_pre"] is None            # 10 + 2 = 12 games, under 30
    st["prior"]["venue_prev"]["900"] = [20, 22]
    close(ti.hitter_inputs_on(st, "2027-04-03", A)["park_pre"], (10 + 22) / (10 + 20))   # this season's 10 HR in 10 games + last season's 22 in 20 games, over 30


def test_a_pitchers_window_is_his_last_250():
    st = ti.new_state(2027)
    rows = [row(1, 10, 50, "R", "FF") for _ in range(300)] + [row(1, 10, 50, "R", "CH") for _ in range(100)]
    ti.apply_bbe(st, rows, 2027, None)
    ti.trim_decks(st)
    assert len(st["pit"]["50"]["ra"]) == 250 and len(st["pit"]["50"]["rs"]["R"]) == 250
    mix, src = ti.mix_of(st, "50", "R")
    assert src == "side" and abs(mix["CH"] - 100 / 250) < TOL and abs(mix["FF"] - 150 / 250) < TOL


def test_pregame_only_the_state_must_stop_the_day_before_and_a_doubleheader_reads_the_same_numbers():
    st = build_direct()
    for bad in ("2027-04-01", "2027-03-31"):
        try:
            ti.hitter_inputs_on(st, bad, A)
        except ValueError as e:
            assert "pregame" in str(e)
        else:
            raise AssertionError("a state through 04-01 must not answer for a game on " + bad)
    g1, g2 = ti.hitter_inputs_on(st, "2027-04-02", A), ti.hitter_inputs_on(st, "2027-04-02", dict(A))
    assert g1 == g2, "a doubleheader's second game reads the day's one pregame state"
    # advancing is idempotent: the same day twice changes nothing
    before = json.dumps(st, sort_keys=True)
    s = ti.summarize_box(day1_box(), {"pk": 101, "date": "2027-04-01", "venue": 900, "home": 1, "away": 2})
    ti.advance_day(st, "2027-04-01", rows_day1(), [s], {101})
    assert json.dumps(st, sort_keys=True) == before


def test_a_missing_batted_ball_day_is_recorded_not_hidden():
    st = ti.new_state(2027)
    ti.advance_day(st, "2027-04-01", None, [], None)
    assert st["bbe_missing"] == ["2027-04-01"] and st["through"] == "2027-04-01"


def test_the_state_round_trips_through_gzip_json():
    st = build_direct()
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "sub", "state_2027.json.gz")
        ti.write_state(st, p)
        back = ti.read_state(p)
        assert back == json.loads(json.dumps(st))
        assert ti.hitter_inputs_on(back, "2027-04-02", A) == ti.hitter_inputs_on(st, "2027-04-02", A)
        assert os.path.getsize(p) < 20000


def test_box_summary_reads_starters_by_batting_order():
    s = ti.summarize_box(day1_box(), {"pk": 101, "date": "2027-04-01", "venue": 900, "home": 1, "away": 2})
    got = {(h["pid"], h["team"], h["opp"], h["spot"], h["spid"]) for h in ti.starters_of(s)}
    assert got == {("10", "1", "2", 2, "50"), ("11", "2", "1", 3, "51")}
    assert s["teams"]["1"]["R"] == 1 and s["teams"]["2"]["R"] == 0


# ── the same world through the files, the fetcher and the CLI paths ──

def fake_get_factory():
    def stats(d):
        return {"stats": [{"splits": [{"player": {"id": int(k)}, "stat": v} for k, v in d.items()]}]}

    sched = {2025: [(11, "2025-04-01", 900)], 2026: [(1, "2026-04-01", 900), (2, "2026-04-02", 900)], 2027: [(101, "2027-04-01", 900)]}

    def game(pk, day, venue):
        return {"gamePk": pk, "gameType": "R", "officialDate": day, "status": {"abstractGameState": "Final"}, "venue": {"id": venue},
                "teams": {"home": {"team": {"id": 1, "abbreviation": "AAA"}}, "away": {"team": {"id": 2, "abbreviation": "BBB"}}}}

    def get(url):
        if "/schedule" in url:
            y = int(url.split("startDate=")[1][:4])
            mo = int(url.split("startDate=")[1][5:7])
            gs = [game(*g) for g in sched.get(y, []) if int(g[1][5:7]) == mo]
            return {"dates": [{"date": g["officialDate"], "games": [g]} for g in gs]}
        if "/boxscore" in url:
            return day1_box()
        if "group=hitting" in url:
            return stats(HIT25)
        if "group=pitching" in url:
            return stats(PIT25)
        raise AssertionError(url)
    return get


def write_bbe(d, day, rows):
    with open(os.path.join(d, f"bbe_{day}.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_seed_from_files_equals_the_direct_build():
    with tempfile.TemporaryDirectory() as d:
        bbe = os.path.join(d, "bbe")
        os.makedirs(bbe)
        write_bbe(bbe, "2025-04-01", rows_2025())
        r26 = rows_2026()
        write_bbe(bbe, "2026-04-01", [r for r in r26 if r["game_pk"] in (1, 999)])
        write_bbe(bbe, "2026-04-02", [r for r in r26 if r["game_pk"] == 2])
        write_bbe(bbe, "2027-04-01", rows_day1())
        f = ti.Fetcher(os.path.join(d, "cache"), sleep=0, get=fake_get_factory())
        st = ti.seed(2027, "2027-04-01", bbe, f, first_year=2025, log=lambda *_: None)
        want = build_direct()
        want["teams"] = st["teams"]
        for k in ("_prev_acc",):
            want[k], st[k] = None, None
        assert json.loads(json.dumps(st)) == json.loads(json.dumps(want))
        assert ti.hitter_inputs_on(st, "2027-04-02", A)["o_hr"] == ti.hitter_inputs_on(want, "2027-04-02", A)["o_hr"]


def test_advance_adds_exactly_one_day_and_reads_yesterdays_file():
    with tempfile.TemporaryDirectory() as d:
        bbe = os.path.join(d, "bbe")
        os.makedirs(bbe)
        write_bbe(bbe, "2025-04-01", rows_2025())
        r26 = rows_2026()
        write_bbe(bbe, "2026-04-01", [r for r in r26 if r["game_pk"] in (1, 999)])
        write_bbe(bbe, "2026-04-02", [r for r in r26 if r["game_pk"] == 2])
        f = ti.Fetcher(os.path.join(d, "cache"), sleep=0, get=fake_get_factory())
        st = ti.seed(2027, "2027-03-31", bbe, f, first_year=2025, log=lambda *_: None)
        assert st["through"] == "2027-03-31" and st["prior"]["ready"]
        write_bbe(bbe, "2027-04-01", rows_day1())
        ti.advance_to(st, "2027-04-01", bbe, f, log=lambda *_: None)
        assert st["through"] == "2027-04-01"
        ti.advance_to(st, "2027-04-01", bbe, f, log=lambda *_: None)   # again: nothing happens
        assert st["bx"]["10"] == [5, 4, 2, 1] and st["bat"]["10"]["s"] == [10, 4]
        want = build_direct()
        assert ti.hitter_inputs_on(st, "2027-04-02", A) == ti.hitter_inputs_on(want, "2027-04-02", A)


def test_the_hit_rates_of_the_stat_split_combiner():
    j = {"stats": [{"splits": [{"player": {"id": 1}, "stat": {"hits": 3, "atBats": 10}, "team": {"id": 5}}, {"player": {"id": 1}, "stat": {"hits": 2, "atBats": 5}, "team": {"id": 6}},
                               {"player": {"id": 2}, "stat": {"hits": 9}}]}]}
    got = ti._splits(j)
    assert got["1"]["hits"] == 5 and got["1"]["atBats"] == 15 and got["2"]["hits"] == 9


def test_a_day_with_a_game_still_to_finish_is_not_added():
    base = fake_get_factory()

    def get(url):
        j = base(url)
        if "/schedule" in url and "startDate=2027-04" in url:
            for d in j["dates"]:
                for g in d["games"]:
                    g["status"] = {"abstractGameState": "Live", "detailedState": "In Progress"}
        return j
    with tempfile.TemporaryDirectory() as d:
        bbe = os.path.join(d, "bbe")
        os.makedirs(bbe)
        write_bbe(bbe, "2025-04-01", rows_2025())
        write_bbe(bbe, "2026-04-01", [r for r in rows_2026() if r["game_pk"] in (1, 2)])
        f = ti.Fetcher(os.path.join(d, "cache"), sleep=0, get=get)
        st = ti.seed(2027, "2027-03-31", bbe, f, first_year=2025, log=lambda *_: None)
        try:
            ti.advance_to(st, "2027-04-01", bbe, f, log=lambda *_: None)
        except ValueError as e:
            assert "not final" in str(e)
        else:
            raise AssertionError("a live game's day must not be added")
        assert st["through"] == "2027-03-31"
