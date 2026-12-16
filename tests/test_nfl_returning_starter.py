"""THE RETURNING STARTER (2026-12-15): nfl_features.GAMES_WINDOW and FILL_IN_DROP.

Donovan: "why we keep picking Emmett Johnson when this man Kenneth Walker is like
healthy again". The player form was the last FORM_W CALENDAR weeks, so a starter
back from three missed weeks had one game in his window (under MIN_GP, scored on
last season's carryover) while his fill-in's window was his three starts.

    python3 -m pytest tests/test_nfl_returning_starter.py -v

TEST DATA only: invented players "STARTER", "FILLIN", "WR1" ..., no network.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bots", "nfl"))

import polars as pl  # noqa: E402
import nfl_features as nf  # noqa: E402


def _rows(spec):
    """spec: [(player_id, team, position, week, carries, targets, stat)] -> a weekly stat frame."""
    return pl.DataFrame(spec, schema=["player_id", "team", "position", "week", "carries", "targets", "stat"],
                        orient="row").with_columns(pl.col("week").cast(pl.Int32),
                                                   pl.col("stat").cast(pl.Float64),
                                                   pl.col("carries").cast(pl.Int32),
                                                   pl.col("targets").cast(pl.Int32))


def _kc(starter_weeks, fillin_weeks=range(1, 15), team_weeks=range(1, 15)):
    """KC RBs. STARTER: 20 carries, stat = week number. FILLIN: 4 carries (stat 1) when the starter plays,
    22 carries (stat 100) in a week the starter missed. OTHER: a KC WR in every team week, so the club 'played'."""
    sw = set(starter_weeks)
    rows = [("STARTER", "KC", "RB", w, 20, 2, float(w)) for w in starter_weeks]
    rows += [("FILLIN", "KC", "RB", w, 4 if w in sw else 22, 1, 1.0 if w in sw else 100.0) for w in fillin_weeks]
    rows += [("OTHER", "KC", "WR", w, 0, 7, 5.0) for w in team_weeks]
    return _rows(rows)


def _form(df, w, drop=None):
    r = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[w], games=True, drop=drop)
    return {p: (s, g) for p, s, g in r.select("player_id", "f_stat", "f_gp").iter_rows()}


def test_starter_back_from_three_missed_weeks_keeps_his_own_form():
    # Walker's shape: weeks 1-9, out 10-12, back 13. Week 14's window is his last 4 GAMES: 7, 8, 9, 13.
    df = _kc(starter_weeks=[*range(1, 10), 13])
    s, g = _form(df, 14)["STARTER"]
    assert g == 4
    assert s == (7 + 8 + 9 + 13) / 4
    # the calendar window (the old rule) held one game -> under MIN_GP -> last season's carryover
    old = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[14])
    assert old.filter(pl.col("player_id") == "STARTER")["f_gp"][0] == 1 < nf.MIN_GP


def test_window_never_includes_week_w():
    df = _kc(starter_weeks=range(1, 15))
    s, g = _form(df, 10)["STARTER"]
    assert (s, g) == ((6 + 7 + 8 + 9) / 4, 4)


def test_fillin_absence_weeks_drop_once_the_regular_plays():
    df = _kc(starter_weeks=[*range(1, 10), 13, 14])
    playing = {13: {"STARTER", "FILLIN", "OTHER"}, 14: {"STARTER", "FILLIN", "OTHER"}}
    drops = nf.fill_in_drops(df, playing)
    assert drops[14]["FILLIN"] == frozenset({10, 11, 12})
    assert "STARTER" not in drops[14] and "OTHER" not in drops[14]     # only his position's teammates
    # week 14: FILLIN's last 4 games outside 10-12 are 7, 8, 9, 13, all backup games (stat 1)
    assert _form(df, 14, drops)["FILLIN"] == (1.0, 4)
    # week 13 (the starter's first game back): 6, 7, 8, 9
    assert _form(df, 13, drops)["FILLIN"] == (1.0, 4)
    # without the drop his week-14 window is 10, 11, 12, 13: three starts and one backup game
    s, _ = _form(df, 14)["FILLIN"]
    assert s == (100 * 3 + 1) / 4


def test_regular_still_out_leaves_the_fillin_unchanged():
    df = _kc(starter_weeks=range(1, 10))           # out 10, 11, 12 and not playing week 13 either
    playing = {13: {"FILLIN", "OTHER"}}            # the regular is ruled out for week 13
    drops = nf.fill_in_drops(df, playing)
    assert drops == {}
    assert _form(df, 13, drops)["FILLIN"] == _form(df, 13)["FILLIN"] == ((1 + 100 * 3) / 4, 4)


def test_bye_inside_the_window_still_gives_four_games():
    # bye in week 6: plays 1-5 and 7-9. Week 10's window is 5, 7, 8, 9 (the calendar window held 3 games).
    df = _rows([("P1", "KC", "WR", w, 0, 8, float(w)) for w in (1, 2, 3, 4, 5, 7, 8, 9)])
    s, g = _form(df, 10)["P1"]
    assert g == 4 and s == (5 + 7 + 8 + 9) / 4
    old = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[10])
    assert old["f_gp"][0] == 3


def test_under_min_gp_still_uses_carryover():
    # one game this season: the games window has 1 row, under MIN_GP, so the carryover rule
    # (form only at f_gp >= MIN_GP, last season's baseline below it) still answers for him.
    df = _rows([("ROOKIE", "KC", "RB", 3, 9, 1, 7.0)])
    s, g = _form(df, 10)["ROOKIE"]
    assert g == 1 < nf.MIN_GP


def test_a_returning_wr2_is_not_the_regular():
    # WR1 plays every week; WR2 missed 5-6 and is back. WR3 started 5-6. WR2 is not the top WR: nothing drops.
    rows = [("WR1", "KC", "WR", w, 0, 9, 9.0) for w in range(1, 9)]
    rows += [("WR2", "KC", "WR", w, 0, 6, 6.0) for w in (1, 2, 3, 4, 7, 8)]
    rows += [("WR3", "KC", "WR", w, 0, 6 if w in (5, 6) else 1, 3.0) for w in range(1, 9)]
    df = _rows(rows)
    assert nf.fill_in_drops(df, {8: {"WR1", "WR2", "WR3"}}) == {}


def test_a_man_who_never_missed_is_unchanged_by_the_drop():
    df = _kc(starter_weeks=range(1, 15))
    drops = nf.fill_in_drops(df, {w: {"STARTER", "FILLIN", "OTHER"} for w in range(2, 15)})
    assert drops == {}


def test_switches_off_is_the_old_calendar_roll():
    df = _kc(starter_weeks=[*range(1, 10), 13])
    a = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[14], games=False)
    b = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[14])
    assert a.sort("player_id").equals(b.sort("player_id"))


# ── THE LIVE RULE IS RETURN CASES ONLY (Donovan, 2026-12-15: "once he comes back,
# there's no reason for Emmett Johnson to be ... the called pick over Kenneth
# Walker ... fix whatever makes it like that"). The games window for everyone
# moved 35 team calls with no gain, so only the regular who is back and his
# fill-ins take it; a bye or a bench man's missed game reads as before.

def test_return_cases_name_the_regular_and_his_fillins_only():
    df = _kc(starter_weeks=[*range(1, 10), 13, 14])
    drops, who = nf.return_cases(df, {14: {"STARTER", "FILLIN", "OTHER"}})
    assert drops[14]["FILLIN"] == frozenset({10, 11, 12})
    assert who[14] == {"STARTER", "FILLIN"}          # OTHER (a WR) is not in the case


def test_live_window_games_for_the_case_calendar_for_everyone_else():
    # KC: STARTER back in 13, FILLIN started 10-12. P1 (another club) had a bye in week 11.
    df = pl.concat([_kc(starter_weeks=[*range(1, 10), 13]),
                    _rows([("P1", "BUF", "WR", w, 0, 8, float(w)) for w in (*range(1, 11), 12, 13)])])
    drops, who = nf.return_cases(df, {14: {"STARTER", "FILLIN", "OTHER", "P1"}})
    r = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[14], games=who, drop=drops)
    f = {p: (s, g) for p, s, g in r.select("player_id", "f_stat", "f_gp").iter_rows()}
    assert f["STARTER"] == ((7 + 8 + 9 + 13) / 4, 4)            # his own last four games
    assert f["FILLIN"] == (1.0, 4)                              # his backup games, starts dropped
    assert f["P1"] == ((10 + 12 + 13) / 3, 3)                   # calendar window, bye and all, as before
    assert f["OTHER"] == (5.0, 4)


def test_switch_all_off_means_no_case_no_change():
    # nobody back this week: every man's window is exactly the old calendar roll
    df = _kc(starter_weeks=range(1, 10))
    drops, who = nf.return_cases(df, {13: {"FILLIN", "OTHER"}})
    a = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[13], games=who, drop=drops or None)
    b = nf._roll(df.select(["player_id", "week", "stat"]), ["stat"], weeks=[13])
    assert a.sort("player_id").equals(b.sort("player_id"))
    assert nf.GAMES_WINDOW and nf.FILL_IN_DROP and not nf.GAMES_WINDOW_ALL


def test_a_wr2_who_plays_every_week_is_not_a_fillin():
    # WR1 misses 5-6; WR2 goes 6 targets -> 7: not a jump, so his weeks stand and he is not in the case.
    rows = [("WR1", "KC", "WR", w, 0, 10, 9.0) for w in (1, 2, 3, 4, 7)]
    rows += [("WR2", "KC", "WR", w, 0, 7 if w in (5, 6) else 6, 6.0) for w in range(1, 8)]
    rows += [("WR3", "KC", "WR", w, 0, 9 if w in (5, 6) else 1, 3.0) for w in range(1, 8)]
    drops, who = nf.return_cases(_rows(rows), {8: {"WR1", "WR2", "WR3"}})
    assert set(drops[8]) == {"WR3"}                  # 1 target -> 9 is the fill-in
    assert who[8] == {"WR1", "WR3"}


def test_a_case_ends_once_the_missed_weeks_leave_the_window():
    df = _kc(starter_weeks=[*range(1, 10), *range(13, 20)], fillin_weeks=range(1, 20), team_weeks=range(1, 20))
    drops, who = nf.return_cases(df, {w: {"STARTER", "FILLIN", "OTHER"} for w in (16, 17)})
    assert 16 in who                                 # window 12-15 still holds week 12
    assert 17 not in who and 17 not in drops         # window 13-16: all his own games, nothing to fix
