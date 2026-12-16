"""THE NFL AUDIT (2026-12-15): two live-only holes closed, one measured and left as a switch.

  1. nfl_features.ROLE_FORM_BUILD  the live role defence read a form rolled for the priced week only, so every man ranked on
                                   0 carries and roles went out by player id; live now rolls every played week as build() does.
  2. nfl_features.FRESH_GAMES      a fresh man (no last-season baseline) with MIN_GP+ games this season and a thin calendar
                                   window is scored on his last FORM_W games played instead of dropping off the board.
  3. td_one.FIRST_MISS             the trained rule (absence = the first missed game) as a switch, OFF: replayed, the fill-ins
                                   in week 2+ of an absence scored 38.9% (live said 36.3%, the trained rule 31.5%).

    python3 -m pytest tests/test_nfl_audit_fixes.py -q

TEST DATA only: invented players ("BIGBACK", "AAA_BACKUP", "ROOKIE" ...), no network.
"""
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path[:0] = [os.path.join(ROOT, "bots", "nfl"), os.path.join(ROOT, "bots")]

import polars as pl  # noqa: E402
import pytest  # noqa: E402
import nfl_features as nf  # noqa: E402
import nfl_role_dvp  # noqa: E402
import td_one  # noqa: E402


def _wk(spec):
    """spec: [(player_id, team, position, week, carries, targets, opponent)] -> a weekly stat frame like load_player_stats."""
    df = pl.DataFrame(spec, schema=["player_id", "team", "position", "week", "carries", "targets", "opponent_team"],
                      orient="row")
    return df.with_columns(pl.col("week").cast(pl.Int32), pl.col("carries").cast(pl.Float64),
                           pl.col("targets").cast(pl.Float64), pl.lit(0.0).alias("attempts"),
                           (pl.col("carries") * 4.0).alias("rushing_yards"), pl.lit(0.0).alias("receiving_yards"),
                           pl.lit(0).alias("rushing_tds"), pl.lit(0).alias("receiving_tds"),
                           pl.col("targets").alias("receptions"))


def _club(weeks=range(1, 9)):
    # AAA: BIGBACK carries 20 a game, the backup 2. The backup's id sorts FIRST ("AAA_ ..." < "BIG ..."), which is exactly what
    # the old live rule fell back on when every man ranked on 0. BBB is the defence they face.
    rows = []
    for w in weeks:
        rows += [("BIGBACK", "AAA", "RB", w, 20, 2, "BBB"), ("AAA_BACKUP", "AAA", "RB", w, 2, 1, "BBB"),
                 ("WR_A", "AAA", "WR", w, 0, 8, "BBB"),
                 ("BBB_BACK", "BBB", "RB", w, 15, 2, "AAA"), ("BBB_WR", "BBB", "WR", w, 0, 7, "AAA")]
    return _wk(rows)


# ── 1. the role defence ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_old_live_roles_were_handed_out_by_player_id():
    wk = _club()
    form = nf._roll(wk.select(["player_id", "week", "carries", "targets"]), ["carries", "targets"], weeks=[9])
    roles = nfl_role_dvp.assign_roles(wk, form)          # the old call: form holds week 9 only
    r = {(p, w): x for p, w, x in roles.iter_rows()}
    assert r[("AAA_BACKUP", 8)] == "RB1" and r[("BIGBACK", 8)] == "RB2"     # the bug, reproduced


def test_live_role_form_ranks_the_20_carry_back_first_every_played_week():
    wk = _club()
    rform = nf.role_form(wk, 9, here=set())
    roles = nfl_role_dvp.assign_roles(wk, rform)
    r = {(p, w): x for p, w, x in roles.iter_rows()}
    for w in range(2, 9):                                # week 1 has no trailing form: everyone ranks on 0
        assert r[("BIGBACK", w)] == "RB1" and r[("AAA_BACKUP", w)] == "RB2"


def test_live_role_form_is_builds_roll_for_every_played_week():
    wk = _club()
    played = {int(x): set(g["player_id"].to_list()) for (x,), g in wk.group_by(["week"])}
    drops, gwin = nf._return_window(wk, played)
    built = nf._roll(wk.select(["player_id", "week", "carries", "targets"]), ["carries", "targets"], games=gwin, drop=drops)
    live = nf.role_form(wk, 9, here=set()).filter(pl.col("week") < 9)
    key = ["player_id", "week"]
    assert live.sort(key).select(built.columns).equals(built.sort(key))
    assert nf.role_form(wk, 9, here=set()).filter(pl.col("week") == 9).height == 5    # and week 9 itself


def test_role_population_is_who_plays_week_w():
    wk = _club()
    roster = pl.DataFrame({"player_id": ["BIGBACK", "AAA_BACKUP", "WR_A", "BBB_BACK", "BBB_WR"],
                           "team_now": ["AAA", "AAA", "AAA", "CCC", "BBB"]})   # BBB_BACK traded to CCC
    pop = nf.role_population(wk, roster, 9, on={"AAA", "BBB"}, out={"WR_A"})
    assert set(pop["player_id"].to_list()) == {"BIGBACK", "AAA_BACKUP", "BBB_WR"}   # out-listed and off-slate men leave
    assert set(pop["week"].to_list()) == {9}
    rform = nf.role_form(wk, 9, here=set())
    now = {p: x for p, _, x in nfl_role_dvp.assign_roles(pop, rform).iter_rows()}
    assert now["BIGBACK"] == "RB1" and now["AAA_BACKUP"] == "RB2"
    # no report read: nobody is ruled out
    assert "WR_A" in nf.role_population(wk, roster, 9, on={"AAA"}, out=None)["player_id"].to_list()


def test_allowed_table_credits_the_rb1_carries_to_the_rb1_role():
    wk = _club()
    roles = nfl_role_dvp.assign_roles(wk, nf.role_form(wk, 9, here=set()))
    ra = nfl_role_dvp.role_allowed(wk, roles, weeks=[9])
    cell = ra.filter(pl.col("opponent_team") == "BBB", pl.col("role") == "RB1")
    assert cell["f_oppr_dr_car"][0] == pytest.approx(20.0)    # weeks 5-8: BIGBACK's 20 a game (week 1 is not in the window)


# ── 2. the fresh man ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _fresh():
    rows = [("ROOKIE", "AAA", "RB", w, 10 + w, 1, "BBB") for w in (1, 2, 3, 4, 5)]       # hurt after week 5
    rows += [("ONEGAME", "AAA", "WR", 9, 0, 6, "BBB")]                                    # one game all season
    rows += [("STEADY", "AAA", "WR", w, 0, 6, "BBB") for w in (7, 8, 9, 10)]             # four in the window
    rows += [("VET", "AAA", "TE", w, 0, 4, "BBB") for w in (1, 2, 3)]                     # has a baseline: not fresh
    return _wk(rows)


def test_fresh_thin_names_only_a_fresh_man_with_a_season_and_a_thin_window():
    wk = _fresh()
    assert nf.fresh_thin(wk, {"ROOKIE", "ONEGAME", "STEADY"}, 11) == {"ROOKIE"}
    assert nf.fresh_thin(wk, {"ROOKIE"}, 6) == set()            # week 6: 4 games inside the window, the calendar is fine
    assert nf.fresh_thin(wk, set(), 11) == set()                # VET and everyone with a baseline: never


def test_fresh_man_back_from_missed_weeks_scores_on_his_own_last_four_games():
    wk = _fresh()
    cols = ["carries"]
    cal = nf._roll(wk.select(["player_id", "week", *cols]), cols, weeks=[11])
    assert "ROOKIE" not in cal["player_id"].to_list()           # the old rule: 0 games in weeks 7-10 -> off the board
    thin = nf.fresh_thin(wk, {"ROOKIE", "ONEGAME", "STEADY"}, 11)
    new = nf._roll(wk.select(["player_id", "week", *cols]), cols, weeks=[11], games={11: thin})
    f = {p: (c, g) for p, c, g in new.select("player_id", "f_carries", "f_gp").iter_rows()}
    assert f["ROOKIE"] == ((12 + 13 + 14 + 15) / 4, 4)          # weeks 2-5, his own
    assert f["ONEGAME"] == (0.0, 1) and f["STEADY"][1] == 4     # everyone else: the calendar window, as before
    assert {p: v for p, v in f.items() if p != "ROOKIE"} == \
        {p: (c, g) for p, c, g in cal.select("player_id", "f_carries", "f_gp").iter_rows()}


def test_switches():
    assert nf.ROLE_FORM_BUILD and nf.FRESH_GAMES
    assert td_one.FIRST_MISS is False        # replayed: the live rule is closer (td_one.py FIRST_MISS); the trained rule is a switch


# ── 3. the fill-in boost: the first missed game only ─────────────────────────────────────────────────────────────────────

def _touches(rb1_weeks):
    """AAA: RB1 an every-down back (in `rb1_weeks`), RB2 the backup, WR1; BBB for league spread. Weeks 1-6."""
    rows = []
    for w in range(1, 7):
        if w in rb1_weeks:
            rows += [{"player_id": "RB1", "team": "AAA", "week": w, "rush": 1, "out_rush": i % 2, "ay": None, "rz": int(i < 4), "yac": None} for i in range(18)]
        rows += [{"player_id": "RB2", "team": "AAA", "week": w, "rush": 1, "out_rush": i % 2, "ay": None, "rz": int(i < 1), "yac": None} for i in range(6)]
        rows += [{"player_id": "RB2", "team": "AAA", "week": w, "rush": 0, "out_rush": 0, "ay": -1.0, "rz": 0, "yac": 5.0}]
        rows += [{"player_id": "WR1", "team": "AAA", "week": w, "rush": 0, "out_rush": 0, "ay": 16.0, "rz": int(i < 1), "yac": 3.0} for i in range(8)]
        rows += [{"player_id": "WR9", "team": "BBB", "week": w, "rush": 0, "out_rush": 0, "ay": 9.0, "rz": 0, "yac": 4.0} for _ in range(7)]
        rows += [{"player_id": "RB9", "team": "BBB", "week": w, "rush": 1, "out_rush": 0, "ay": None, "rz": 1, "yac": None} for _ in range(12)]
    return pl.DataFrame(rows, schema={"player_id": pl.Utf8, "team": pl.Utf8, "week": pl.Int32, "rush": pl.Int32, "out_rush": pl.Int8,
                                      "ay": pl.Float64, "rz": pl.Int8, "yac": pl.Float64})


def _pct(monkeypatch, tch, week, out, first_miss):
    monkeypatch.setattr(td_one, "touches", lambda p: p)          # the test hands touches in directly
    monkeypatch.setattr(td_one, "FIRST_MISS", first_miss)
    tbl = pl.DataFrame({"player_id": ["RB2", "WR1", "RB9", "WR9"], "team": ["AAA", "AAA", "BBB", "BBB"],
                        "position": ["RB", "WR", "RB", "WR"], "f_gp": [4.0] * 4, "f_xtd": [0.2, 0.3, 0.4, 0.1]})
    v2 = {"RB2": 40.0, "WR1": 50.0, "RB9": 60.0, "WR9": 45.0}
    return td_one.score_week(tbl, v2, 2099, week, out, pbp=tch, positions={"RB1": "RB"})


def test_last_game_is_who_touched_the_ball_in_his_clubs_last_game():
    tch = _touches(rb1_weeks={1, 2, 3, 4})
    lg = set(map(tuple, td_one.last_game(tch, 5).iter_rows()))
    assert ("RB1", "AAA") in lg
    lg6 = set(map(tuple, td_one.last_game(tch, 6).iter_rows()))
    assert ("RB1", "AAA") not in lg6 and ("RB2", "AAA") in lg6


def test_first_missed_week_still_boosts_the_fill_in(monkeypatch):
    tch = _touches(rb1_weeks={1, 2, 3, 4})                       # RB1 sits week 5: his first miss
    boosted = _pct(monkeypatch, tch, 5, {"RB1"}, True)
    plain = _pct(monkeypatch, tch, 5, set(), True)
    assert boosted["RB2"] > plain["RB2"]                         # as trained: the boost is there


def test_trained_rule_gives_no_boost_in_the_second_missed_week(monkeypatch):
    tch = _touches(rb1_weeks={1, 2, 3, 4})                       # RB1 sat week 5 and is still out week 6
    new = _pct(monkeypatch, tch, 6, {"RB1"}, True)
    nobody = _pct(monkeypatch, tch, 6, set(), True)
    old = _pct(monkeypatch, tch, 6, {"RB1"}, False)
    assert new == nobody                                         # training never counted week 2 of an absence
    assert old["RB2"] > new["RB2"]                               # the live rule (the default) does
