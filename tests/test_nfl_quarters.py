"""nfl_quarters.py on TEST rows (no real player or game): quarters add up to the box, or the man's game is not written."""
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bots" / "nfl"))
import nfl_quarters as q  # noqa: E402


def play(**kw):
    base = {"play_id": 1, "week": 1, "qtr": 1, "two_point_attempt": 0, "pass_attempt": 0, "rush_attempt": 0, "field_goal_attempt": 0,
            "extra_point_attempt": 0, "complete_pass": 0, "pass_touchdown": 0, "rush_touchdown": 0, "interception": 0,
            "receiving_yards": None, "passing_yards": None, "rushing_yards": None, "lateral_receiving_yards": None, "lateral_rushing_yards": None,
            "receiver_player_id": None, "passer_player_id": None, "rusher_player_id": None, "kicker_player_id": None,
            "lateral_receiver_player_id": None, "lateral_rusher_player_id": None, "field_goal_result": None, "extra_point_result": None}
    return {**base, **kw}


def week(pid, **kw):
    base = {"player_id": pid, "week": 1, "team": "TEST", "receptions": 0, "targets": 0, "receiving_yards": 0, "carries": 0, "rushing_yards": 0,
            "passing_yards": 0, "receiving_tds": 0, "rushing_tds": 0, "passing_tds": 0, "passing_interceptions": 0, "fg_made": 0, "pat_made": 0}
    return {**base, **kw}


PBP = pl.DataFrame([
    play(qtr=1, pass_attempt=1, complete_pass=1, passing_yards=20, receiving_yards=20, passer_player_id="qb", receiver_player_id="wr"),
    play(qtr=3, pass_attempt=1, complete_pass=0, passer_player_id="qb", receiver_player_id="wr"),
    play(qtr=2, rush_attempt=1, rushing_yards=5, rush_touchdown=1, rusher_player_id="rb"),
    play(qtr=2, two_point_attempt=1, rush_attempt=1, rushing_yards=2, rusher_player_id="rb"),
    play(qtr=5, field_goal_attempt=1, field_goal_result="made", kicker_player_id="k"),
], infer_schema_length=None)
WEEKLY = pl.DataFrame([
    week("qb", passing_yards=20), week("wr", receptions=1, targets=2, receiving_yards=20),
    week("rb", carries=1, rushing_yards=5, rushing_tds=1), week("k", fg_made=1), week("quiet"),
    week("wrong", receiving_yards=7),
], infer_schema_length=None)


def test_periods_add_up_or_the_game_is_left_out():
    got, kept, dropped = q.season_games(2026, PBP, WEEKLY, {"qb", "wr", "rb", "k", "quiet", "wrong"})
    i = q.FIELDS.index
    assert (kept, dropped) == (5, 1) and "wrong" not in got
    assert got["wr"]["2026-1"]["1"][i("recyd")] == 20 and got["wr"]["2026-1"]["3"][i("tgt")] == 1 and got["wr"]["2026-1"]["3"][i("rec")] == 0
    assert got["rb"]["2026-1"] == {"2": [0, 0, 0, 1, 5, 0, 1, 0, 0, 0]}   # the two-point try is nobody's
    assert got["k"]["2026-1"]["5"][i("kick")] == 3
    assert got["quiet"]["2026-1"] == {}   # he played and did nothing countable: a real zero
