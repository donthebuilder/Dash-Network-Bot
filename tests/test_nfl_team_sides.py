"""nfl_team_sides.py: what a club's offense does and what its defense allows, over the season and its last 10 / 5 / 3 games.

TEST DATA throughout: made-up plays, made-up clubs and player ids, no network.

Run: PYTHONPATH=.:bots python3 -m pytest -q tests/test_nfl_team_sides.py
"""
import json
import sys
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots" / "nfl"))
import nfl_team_sides as TS  # noqa: E402

POSITIONS = {"TEST-RB": "RB", "TEST-FB": "FB", "TEST-WR": "WR", "TEST-TE": "TE", "TEST-QB": "QB"}
BLANK = {"play_type": None, "down": 1, "yardline_100": 60, "yards_gained": 0, "run_location": None, "run_gap": None, "air_yards": None,
         "yards_after_catch": None, "rush_attempt": 0, "pass_attempt": 0, "complete_pass": 0, "sack": 0, "interception": 0, "touchdown": 0,
         "rush_touchdown": 0, "pass_touchdown": 0, "td_team": None, "two_point_attempt": 0, "two_point_conv_result": None, "extra_point_result": None,
         "field_goal_result": None, "third_down_converted": 0, "third_down_failed": 0, "rusher_player_id": None, "receiver_player_id": None,
         "qb_dropback": 0, "success": 0}
TEXT = {"game_id", "season_type", "posteam", "defteam", "play_type", "run_location", "run_gap", "td_team", "two_point_conv_result",
        "extra_point_result", "field_goal_result", "rusher_player_id", "receiver_player_id"}
SCHEMA = {k: pl.String if k in TEXT else pl.Float64 for k in ("game_id", "season_type", "week", "posteam", "defteam", "fixed_drive", "play_id", *BLANK)}
CHARTED = {"rushers", "box"}


def run(yds, who="TEST-RB", **k):
    return {"play_type": "run", "rush_attempt": 1, "rusher_player_id": who, "yards_gained": yds, **k}


def catch(yds, who="TEST-WR", air=5, **k):
    return {"play_type": "pass", "pass_attempt": 1, "complete_pass": 1, "receiver_player_id": who, "yards_gained": yds, "air_yards": air,
            "yards_after_catch": yds - air, **k}


def miss(who="TEST-WR", air=10, **k):
    return {"play_type": "pass", "pass_attempt": 1, "receiver_player_id": who, "air_yards": air, **k}


def sack(yds=-7, **k):
    return {"play_type": "pass", "pass_attempt": 1, "sack": 1, "yards_gained": yds, **k}


def kick(kind, **k):
    return {"play_type": kind, **k}


def score(play, club="A"):
    return {**play, "touchdown": 1, "td_team": club, ("rush_touchdown" if play["play_type"] == "run" else "pass_touchdown"): 1}


XP = {"play_type": "extra_point", "down": None, "extra_point_result": "good"}


def game(drives, week=1, season_type="REG"):
    """drives = [(club with the ball, club defending, [plays])]."""
    teams = "_".join(sorted({t for d in drives for t in d[:2]}))
    return [{**BLANK, **p, "game_id": f"TEST_{week:02d}_{teams}", "season_type": season_type, "week": week, "posteam": off, "defteam": dfn, "fixed_drive": i,
             "play_id": 100 * i + n} for i, (off, dfn, plays) in enumerate(drives, 1) for n, p in enumerate(plays)]


def block(*games):
    rows = [r for g in games for r in g]
    charting = [{"game_id": r["game_id"], "play_id": r["play_id"], "rushers": r.get("rushers"), "box": r.get("box")} for r in rows if CHARTED & set(r)]
    return TS.build_from(pl.DataFrame([{k: r[k] for k in SCHEMA} for r in rows], schema=SCHEMA), POSITIONS, 2026,
                         pl.DataFrame(charting, schema=TS.NO_CHARTING.schema))


def offense(*games, club="A", window="season"):
    return TS.cell(block(*games), "offense", club, window)


def test_a_ten_yard_run_counts_and_a_nine_yard_run_does_not():
    c = offense(game([("A", "B", [run(10), run(9), run(2), run(-1)])]))
    assert (c["car"], c["ruyd"], c["run10"], c["ypc"], c["run10_pct"]) == (4, 20, 1, 5.0, 25.0)


def test_a_twenty_yard_catch_counts_and_a_nineteen_yard_catch_does_not():
    c = offense(game([("A", "B", [catch(20, air=12), catch(19, air=3), miss(air=6), sack()])]))
    assert (c["tgt"], c["rec"], c["recyd"], c["ypr"]) == (3, 2, 39, 19.5)
    assert (c["pass20"], c["att"], c["pass20_pct"]) == (1, 3, 33.3)                     # a sack is not a throw
    assert (c["yac"], c["yac_rec"], c["air"], c["adot"]) == (24, 12.0, 21, 7.0)


def test_pass_rate_sacks_and_interceptions_leave_kneel_downs_out():
    kneel = run(-1, "TEST-QB", play_type="qb_kneel")
    c = offense(game([("A", "B", [run(4), kneel, sack(), miss(interception=1), catch(5)])]))
    assert (c["plays"], c["dropbacks"], c["pass_rate"], c["sacks"], c["ints"]) == (4, 3, 75.0, 1, 1)
    assert c["car"] == 2                                                                # the league counts a kneel-down as a carry


def test_run_direction_and_gap():
    c = offense(game([("A", "B", [run(12, run_location="left", run_gap="end"), run(3, run_location="left", run_gap="guard"),
                                  run(4, run_location="middle"), run(1, run_location="right", run_gap="tackle"), run(0)])]))
    assert [c[f"{d}_{s}"] for d in ("left", "middle", "right") for s in ("car", "yds", "10")] == [2, 15, 1, 1, 4, 0, 1, 1, 0]
    assert (c["left_end_yds"], c["left_end_10"], c["left_guard_car"], c["left_tackle_car"], c["right_tackle_car"]) == (12, 1, 1, 0, 1)
    assert c["car"] == 5                                                                # one carry has no charted direction


def test_third_downs():
    c = offense(game([("A", "B", [run(3, down=3, third_down_converted=1), miss(down=3, third_down_failed=1), sack(down=3, third_down_failed=1),
                                  run(9, down=2), kick("no_play", down=3)])]))
    assert (c["third"], c["third_conv"], c["third_pct"]) == (3, 1, 33.3)


def test_a_red_zone_trip_is_counted_once_a_drive():
    c = offense(game([
        ("A", "B", [catch(40, yardline_100=60), run(5, yardline_100=20), run(5, yardline_100=15), score(run(10, yardline_100=10)), XP]),
        ("A", "B", [run(3, yardline_100=18), kick("field_goal", down=4, yardline_100=15, field_goal_result="made")]),
        ("A", "B", [run(3, yardline_100=21), kick("field_goal", down=4, yardline_100=21, field_goal_result="missed")]),     # the 21 is not in
        ("A", "B", [score(catch(55, yardline_100=55)), XP]),                                                                # never at the 20
    ]))
    assert (c["drives"], c["rz_trips"], c["rz_trip_td"], c["rz_td_pct"]) == (4, 2, 1, 50.0)
    assert (c["pts"], c["pts_drive"]) == (17, 4.25)                                     # 7 + 3 + 0 + 7
    assert (c["rz_car"], c["rutd"], c["rectd"]) == (4, 1, 1)


def test_only_the_offenses_own_points_and_only_real_drives():
    b = block(game([
        ("A", "B", [miss(interception=1, touchdown=1, td_team="B")]), ("B", "A", [XP]),                       # a pick-six is nobody's drive points
        ("A", "B", [{**run(-1, "TEST-QB"), "play_type": "qb_kneel"}]),                                         # kneel-downs only: no drive
        ("B", "A", [kick("kickoff", down=None)]),                                                              # a return only: no drive
        ("B", "A", [score(run(2, yardline_100=2), "B"),
                    run(2, yardline_100=2, down=None, two_point_attempt=1, two_point_conv_result="success")]),
    ]))
    a, other = TS.cell(b, "offense", "A"), TS.cell(b, "offense", "B")
    assert (a["drives"], a["pts"], a["ints"]) == (1, 0, 1)
    assert (other["drives"], other["pts"], other["car"], other["rutd"], other["rz_car"]) == (1, 8, 1, 1, 1)    # the two-point run is no carry


def test_position_groups_add_up_to_the_club():
    c = offense(game([("A", "B", [run(5), run(2, "TEST-FB"), run(8, "TEST-QB"), run(6, "TEST-WR"), catch(9, "TEST-TE"), miss("TEST-RB"),
                                  score(catch(11, "TEST-WR")), catch(3, "TEST-NOBODY")])]))
    assert (c["rb_car"], c["rb_ruyd"], c["rb_tgt"], c["rb_rec"]) == (2, 7, 1, 0)        # a fullback is a back
    assert (c["wr_car"], c["wr_recyd"], c["wr_rectd"], c["te_rec"], c["qb_ruyd"], c["oth_rec"]) == (1, 11, 1, 1, 8, 1)
    for s in ("car", "ruyd", "rutd", "tgt", "rec", "recyd", "rectd"):
        assert sum(c[f"{g}_{s}"] for g in TS.GROUPS) == c[s], s


def test_windows_are_the_clubs_own_last_games():
    # A plays weeks 1-12 with a bye in week 11: one carry a game, worth the week's number
    games = [game([("A", "B", [run(w)]), ("B", "A", [run(1)])], week=w) for w in range(1, 13) if w != 11]
    got = {w: offense(*games, window=w) for w in ("season", "l10", "l5", "l3")}
    assert {w: c["g"] for w, c in got.items()} == {"season": 11, "l10": 10, "l5": 5, "l3": 3}
    assert got["l3"]["ruyd"] == 12 + 10 + 9                                             # the bye is skipped, not counted
    assert got["l5"]["ruyd"] == 12 + 10 + 9 + 8 + 7
    assert got["season"]["ruyd"] == sum(range(1, 13)) - 11
    assert offense(*games[:4], window="l5")["g"] == 4                                   # says how many games are really there


def test_the_two_sides_agree():
    plays = [catch(22), run(14, yardline_100=19), score(run(5, yardline_100=5)), XP, sack(), miss(interception=1)]
    b = block(game([("A", "B", plays), ("B", "A", [run(3), kick("punt", down=4)])]), game([("C", "A", [run(7)]), ("A", "C", [run(1)])], week=2))
    alone = block(game([("A", "B", plays), ("B", "A", [run(3), kick("punt", down=4)])]))
    for w in TS.WINDOWS:
        assert alone["offense"]["A"][w] == alone["defense"]["B"][w]                     # A's offense against B IS B's defense against A
        assert alone["offense"]["B"][w] == alone["defense"]["A"][w]
    for col in TS.COLUMNS:
        if col not in TS.RATES:
            assert sum(TS.cell(b, "offense", t)[col] for t in "ABC") == sum(TS.cell(b, "defense", t)[col] for t in "ABC"), col


def test_five_rushers_is_a_blitz_and_a_scramble_is_a_dropback():
    drop = {"qb_dropback": 1}
    c = offense(game([("A", "B", [
        catch(12, rushers=5, box=6, success=1, **drop), sack(-6, rushers=6, box=6, **drop), run(9, "TEST-QB", rushers=5, box=5, success=1, **drop),
        score(catch(30, rushers=4, box=6, success=1, **drop)), miss(rushers=3, box=6, **drop),
        miss(rushers=0, box=0, **drop), miss(rushers=56, box=6, **drop), miss(**drop)])]))                   # uncharted, a slip, no charting at all
    assert (c["blz_n"], c["blz_yds"], c["blz_ypp"], c["blz_succ"], c["blz_succ_pct"], c["blz_td"]) == (3, 15, 5.0, 2, 66.7, 0)
    assert (c["nob_n"], c["nob_ypp"], c["nob_succ_pct"], c["nob_td"]) == (2, 15.0, 50.0, 1)
    assert (c["blz_of"], c["blz_pct"], c["box_of"], c["dropbacks"]) == (5, 60.0, 0, 7)


def test_the_box_is_split_three_ways_and_both_sides_read_it():
    plays = [run(2, box=8), score(run(1, box=9, success=1)), run(5, box=7, success=1), run(11, box=6, success=1), run(3, box=0),
             run(2, box=8, down=None, two_point_attempt=1)]
    b = block(game([("A", "B", plays)]))
    c = TS.cell(b, "offense", "A")
    assert [c[f"{k}_n"] for k in ("box8", "box7", "box6")] == [2, 1, 1] and (c["box_of"], c["box8_pct"]) == (4, 50.0)
    assert (c["box8_yds"], c["box8_ypp"], c["box8_td"], c["box8_succ_pct"], c["box6_ypp"]) == (3, 1.5, 1, 50.0, 11.0)
    assert b["defense"]["B"] == b["offense"]["A"]


def test_an_interception_run_back_is_not_the_offenses_touchdown():
    c = offense(game([("A", "B", [miss(rushers=5, qb_dropback=1, interception=1, touchdown=1, td_team="B")])]))
    assert (c["blz_n"], c["blz_td"]) == (1, 0)


def test_charting_that_is_late_or_missing_is_said_and_never_a_zero_rate():
    b = block(game([("A", "B", [run(4, box=8)])], week=1), game([("A", "B", [run(6)])], week=2))
    c = TS.cell(b, "offense", "A")
    assert (b["through_week"], b["counted_to"], c["g"], c["chart_g"], c["box8_n"]) == (2, 1, 2, 1, 1)
    none = block(game([("A", "B", [run(4)])]))
    c = TS.cell(none, "offense", "A")
    assert none["counted_to"] is None and (c["chart_g"], c["blz_pct"], c["box8_pct"], c["box8_ypp"]) == (0, None, None, None) and c["car"] == 1


def test_playoff_games_stand_in_their_own_block():
    b = block(game([("A", "B", [run(4, box=8)])], week=18), game([("A", "C", [run(60, box=6)])], week=19, season_type="POST"))
    assert TS.cell(b, "offense", "A")["ruyd"] == 4 and TS.cell(b, "offense", "A")["box6_n"] == 0 and (b["through_week"], b["counted_to"]) == (18, 18)
    post = b["playoffs"]
    a = dict(zip(b["columns"], post["offense"]["A"]))
    assert (post["through_week"], post["counted_to"], a["g"], a["ruyd"], a["box6_n"]) == (19, 19, 1, 60, 1)
    assert set(post["defense"]) == {"C"} and post["defense"]["C"] == post["offense"]["A"]


def test_preseason_and_playoffs_are_left_out():
    real = game([("A", "B", [run(4)])], week=2)
    b = block(game([("A", "B", [run(50)])], season_type="PRE"), real, game([("A", "B", [run(60)])], week=19, season_type="POST"))
    assert TS.cell(b, "offense", "A")["ruyd"] == 4 and b["through_week"] == 2
    assert block(game([("A", "B", [run(50)])], season_type="PRE")) == {}


def test_no_rate_without_a_count_and_the_shape_is_plain_json():
    b = block(game([("A", "B", [run(4)])]))
    c = TS.cell(b, "offense", "A")
    assert c["ypr"] is None and c["third_pct"] is None and c["rz_td_pct"] is None       # nothing to divide by: never a 0
    assert list(b) == ["season", "through_week", "counted_to", "windows", "columns", "offense", "defense"]
    assert all(len(row) == len(b["columns"]) for side in ("offense", "defense") for club in b[side].values() for row in club.values())
    assert json.loads(json.dumps(b)) == b


def test_the_build_puts_it_in_the_extra_file_which_ships_plain():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sealed_data_ts", ROOT / "bots" / "sealed_data.py")
    sealed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sealed)
    bot = (ROOT / "bots" / "nfl" / "nfl_bot.py").read_text()
    assert '("team_sides", nfl_team_sides.build, stat_season)' in bot
    assert '("disruption", "usage", "snap_movers", "team_sides")' in bot
    assert "\n  nfl_matchup_extra.json\n" in (ROOT / ".github" / "scripts" / "publish_data.sh").read_text()
    assert sealed.seal_class("nfl_matchup_extra.json") == "plain"
