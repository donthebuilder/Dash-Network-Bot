"""bots/nfl/nfl_td_log.py -- a call the bot has not graded yet is PENDING, not a disagreement (2026-11-29).

What happened: week 12, 2026. The run that graded Thursday's games had the fresh graded-calls file on disk; the TD board log
step read the branch's copy, one run old, where two called men were still pending. `(None == "hit") == bool(True)` is False,
so both were counted as disagreements, the step refused to write ANY row and exited 1 under continue-on-error. The run was
green, the site found no graded rows, and 109 touchdown rows sat ungraded for days.

TEST DATA only: every name, id and game below is made up.

Run: python3 -m pytest tests/test_nfl_td_log_pending.py -q
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bots", "nfl"))
import nfl_td_log as T  # noqa: E402

UTC = dt.timezone.utc
KICK_A = dt.datetime(2030, 11, 28, 18, 0, tzinfo=UTC)
KICK_B = dt.datetime(2030, 11, 28, 21, 30, tzinfo=UTC)
LOCKED = dt.datetime(2030, 11, 28, 12, 0, tzinfo=UTC)


def _row(pid, team, score):
    return {"player_id": pid, "player": f"Test {pid}", "team": team, "position": "RB", "score": score, "market": "TD"}


def _sources(result_a, result_b, b_scored=True):
    run = {"run_id": "run-test", "week": 12, "file": "x", "generated_at": LOCKED,
           "board": [_row("A1", "AAA", 90), _row("B1", "CCC", 80), _row("A2", "BBB", 70), _row("B2", "DDD", 60)]}
    games = [{"game_id": "G_A", "week": 12, "date": "2030-11-28", "kick": KICK_A, "home": "AAA", "away": "BBB"},
             {"game_id": "G_B", "week": 12, "date": "2030-11-28", "kick": KICK_B, "home": "CCC", "away": "DDD"}]
    calls = {(12, "A1"): {"role": "TOP", "espn_game_id": "1", "bot_result": result_a},
             (12, "B1"): {"role": "TOP", "espn_game_id": "2", "bot_result": result_b}}
    tds = {("G_A", "A1"): 1}
    if b_scored:
        tds[("G_B", "B1")] = 2
    played = {("G_A", "A1"), ("G_A", "A2"), ("G_B", "B1"), ("G_B", "B2")}
    return {"runs": [run], "calls": calls, "nflverse": (games, {"G_A", "G_B"}, tds, played)}


def test_grade_check_truth_table():
    assert T.grade_check("hit", True) == "agree"
    assert T.grade_check("miss", False) == "agree"
    assert T.grade_check("void", True) == "agree"
    assert T.grade_check("hit", False) == "disagree"
    assert T.grade_check("miss", True) == "disagree"
    assert T.grade_check("hit", None) == "disagree"      # the bot says he scored, the log says he did not dress
    assert T.grade_check(None, True) == "pending"         # the case that stopped week 12
    assert T.grade_check(None, False) == "pending"
    assert T.grade_check(None, None) == "pending"


def test_a_pending_call_holds_its_game_and_the_rest_is_written():
    rows, check = T.build(2030, sources=_sources("hit", None))
    assert check["disagree"] == [], "a pending call is not a disagreement"
    assert check["held_games"] == ["G_B"] and check["pending"] == [(12, "Test B1")]
    assert {r["game_id"] for r in rows} == {"G_A"}, "the graded game is written, the pending one is held back whole"
    a1 = next(r for r in rows if r["player_id"] == "A1")
    assert a1["status"] == "called" and a1["hit"] is True and a1["tds"] == 1


def test_next_run_writes_the_held_game():
    rows, check = T.build(2030, sources=_sources("hit", "hit"))
    assert check["held_games"] == [] and check["disagree"] == [] and check["agree"] == 2
    assert {r["game_id"] for r in rows} == {"G_A", "G_B"}


def test_a_real_disagreement_still_refuses():
    rows, check = T.build(2030, sources=_sources("hit", "miss"))       # the bot says miss, the play-by-play says he scored
    assert check["disagree"] == [(12, "Test B1", "miss", True)]


def test_calls_reads_this_runs_fresh_file_and_never_a_sealed_copy(tmp_path=None):
    import tempfile
    d = str(tmp_path) if tmp_path else tempfile.mkdtemp()
    branch = {"nfl_game_calls_graded_2030_w12.json": {"week": 12, "games": [{"game_id": "9", "calls": [{"player_id": "A1", "role": "TOP", "result": None}]}]},
              "nfl_game_calls_graded_2030_w11.json": {"week": 11, "games": [{"game_id": "8", "calls": [{"player_id": "Z9", "role": "TD", "result": "miss"}]}]}}
    old = (T.data_files, T.show)
    asked = []
    try:
        # a live week is on the branch as <name>.sealed beside the opened plain copy: only the .json is read
        T.data_files = lambda prefix: sorted(list(branch) + ["nfl_game_calls_graded_2030_w12.json.sealed"])
        T.show = lambda n: (asked.append(n), json.dumps(branch[n]))[1]
        assert T.calls(2030)[(12, "A1")]["bot_result"] is None, "with no fresh file the branch's copy is read"
        with open(os.path.join(d, "nfl_game_calls_graded_2030_w12.json"), "w", encoding="utf-8") as fh:
            json.dump({"week": 12, "games": [{"game_id": "9", "calls": [{"player_id": "A1", "role": "TOP", "result": "hit"}]}]}, fh)
        asked.clear()
        got = T.calls(2030, d)
        assert got[(12, "A1")]["bot_result"] == "hit", "this run's graded file wins over the branch's older copy"
        assert got[(11, "Z9")]["bot_result"] == "miss", "a week this run did not write still comes from the branch"
        assert "nfl_game_calls_graded_2030_w12.json" not in asked and not any(n.endswith(".sealed") for n in asked)
    finally:
        T.data_files, T.show = old


if __name__ == "__main__":
    for fn in (test_grade_check_truth_table, test_a_pending_call_holds_its_game_and_the_rest_is_written,
               test_next_run_writes_the_held_game, test_a_real_disagreement_still_refuses,
               test_calls_reads_this_runs_fresh_file_and_never_a_sealed_copy):
        fn()
    print("test_nfl_td_log_pending: ok")


def test_a_final_game_with_no_snap_counts_is_held_whole():
    """2026-12-13: the play-by-play had Sunday's games the same night, the snap counts (who played) did not. Every man read void, and insert()
    never rewrites a row, so a written void would have stuck. A final game with no snap count yet writes nothing and waits. TEST DATA."""
    src = _sources("hit", "hit")
    games, final, tds, played = src["nflverse"]
    src["nflverse"] = (games, final, tds, {x for x in played if x[0] != "G_B"})   # G_B's snap counts not in yet
    rows, check = T.build(2030, sources=src)
    assert {r["game_id"] for r in rows} == {"G_A"}
    assert check["no_snaps"] == ["G_B"] and check["disagree"] == []


def test_a_scorer_is_dressed_whatever_his_snap_row_says():
    src = _sources("hit", "hit")
    games, final, tds, played = src["nflverse"]
    src["nflverse"] = (games, final, tds, {x for x in played if x != ("G_B", "B1")})   # the game has snaps, his row is missing
    rows, check = T.build(2030, sources=src)
    b1 = next(r for r in rows if r["player_id"] == "B1")
    assert b1["dressed"] is True and b1["hit"] is True and check["disagree"] == []
