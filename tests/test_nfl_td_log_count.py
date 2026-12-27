"""bots/nfl/nfl_td_log.py -- every touchdown a man scores counts, and "dressed" means he played (2026-12-27).

What happened: the count was a run by the runner or a catch by the receiver, so a man who scored on a return or a lateral read 0; and "dressed"
was an offensive snap found through one id link, so a man with no link, or a special-teams man, read "did not dress".

TEST DATA only: every name, id and game below is made up.

Run: python3 -m pytest tests/test_nfl_td_log_count.py -q
"""
import datetime as dt
import json
import os
import sys

import polars as pl
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bots", "nfl"))
import nfl_td_log as T  # noqa: E402

UTC = dt.timezone.utc
G = "2030_12_BBB_AAA"
GAMES = [{"game_id": G, "week": 12, "date": "2030-11-28", "kick": dt.datetime(2030, 11, 28, 18, 0, tzinfo=UTC), "home": "AAA", "away": "BBB"}]
COLS = ["game_id", "play_type", "touchdown", "td_player_id", "rusher_player_id", "receiver_player_id", "passer_player_id",
        "kickoff_returner_player_id", "punt_returner_player_id", "fumble_recovery_1_player_id", "two_point_attempt", "play_deleted"]


def pbp(*plays):
    base = {**{c: None for c in COLS}, "game_id": G, "touchdown": 0, "two_point_attempt": 0, "play_deleted": 0}
    return pl.DataFrame([{**base, **p} for p in plays], schema={c: pl.Float64 if c in ("touchdown", "two_point_attempt", "play_deleted") else pl.Utf8 for c in COLS})


def snaps(*rows):
    return pl.DataFrame([{"game_id": G, "pfr_player_id": i, "player": n, "team": t, "offense_snaps": float(o), "defense_snaps": float(d), "st_snaps": float(s)}
                         for i, n, t, o, d, s in rows])


@pytest.mark.parametrize("play", [
    {"play_type": "run", "rusher_player_id": "M"},
    {"play_type": "pass", "passer_player_id": "QB", "receiver_player_id": "M"},
    {"play_type": "pass", "passer_player_id": "QB", "receiver_player_id": "OTHER"},                    # a lateral after the catch
    {"play_type": "run", "rusher_player_id": "OTHER"},                                                # a lateral after the run
    {"play_type": "kickoff", "kickoff_returner_player_id": "M"},
    {"play_type": "punt", "punt_returner_player_id": "M"},
    {"play_type": "run", "rusher_player_id": "OTHER", "fumble_recovery_1_player_id": "M"},             # a fumble brought back or fallen on
    {"play_type": "pass", "passer_player_id": "QB", "receiver_player_id": "OTHER"},                    # an interception brought back
    {"play_type": "field_goal"},                                                                      # a blocked kick brought back
])
def test_every_way_to_score_counts_for_the_scorer_and_nobody_else(play):
    tds, _ = T.count_tds(pbp({**play, "touchdown": 1, "td_player_id": "M"}))
    assert tds == {(G, "M"): 1}


def test_a_thrown_touchdown_is_the_catchers_never_the_passers():
    tds, run_catch = T.count_tds(pbp({"play_type": "pass", "touchdown": 1, "td_player_id": "WR", "passer_player_id": "QB", "receiver_player_id": "WR"}))
    assert tds == run_catch == {(G, "WR"): 1}


def test_a_passer_who_takes_the_lateral_back_scored_it():
    tds, _ = T.count_tds(pbp({"play_type": "pass", "touchdown": 1, "td_player_id": "QB", "passer_player_id": "QB", "receiver_player_id": "WR"}))
    assert tds == {(G, "QB"): 1}


def test_a_nullified_reversed_deleted_two_point_or_team_score_is_nobodys():
    run = {"play_type": "run", "rusher_player_id": "M", "td_player_id": "M", "touchdown": 1}
    tds, _ = T.count_tds(pbp({**run, "play_type": "no_play"}, {**run, "touchdown": 0}, {**run, "play_deleted": 1}, {**run, "two_point_attempt": 1},
                             {**run, "td_player_id": None}))
    assert tds == {}


def test_two_kinds_add_up():
    tds, run_catch = T.count_tds(pbp({"play_type": "run", "rusher_player_id": "M", "td_player_id": "M", "touchdown": 1},
                                     {"play_type": "punt", "punt_returner_player_id": "M", "td_player_id": "M", "touchdown": 1}))
    assert tds == {(G, "M"): 2} and run_catch == {(G, "M"): 1}


def test_any_snap_is_a_snap_and_a_man_with_no_link_is_named():
    on, games, unlinked = T.snap_proof(snaps(("p1", "Test Offense", "AAA", 9, 0, 0), ("p2", "Test Defense", "AAA", 0, 9, 0), ("p3", "Test Special", "AAA", 0, 0, 9),
                                             ("p4", "Test Sat", "AAA", 0, 0, 0), ("p9", "Test Nolink Jr.", "BBB", 9, 0, 0)),
                                       {"p1": "O", "p2": "D", "p3": "S", "p4": "Z"})
    assert on == {(G, "O"), (G, "D"), (G, "S")} and games == {G}
    assert unlinked == {(G, "BBB", "nolink")}


def test_a_part_in_a_play_or_a_line_of_zeros_is_proof():
    assert T.in_a_play(pbp({"play_type": "kickoff", "kickoff_returner_player_id": "R"}, {"play_type": "pass", "passer_player_id": "QB"})) == {(G, "R"), (G, "QB")}
    stats = pl.DataFrame({"week": [12, 12, 11], "team": ["AAA", "CCC", "AAA"], "player_id": ["L", "X", "Y"]})
    assert T.stat_line_proof(stats, GAMES) == {(G, "L")}, "his club's game that week and no other"


def _build(played, tds=None, run_catch=None, unlinked=(), snapped=(G,), calls=None):
    men = [("A1", "Test Alpha", "AAA"), ("B1", "Test Nolink", "BBB"), ("B2", "Test Sat", "BBB")]
    run = {"run_id": "run-test", "week": 12, "file": "x", "generated_at": dt.datetime(2030, 11, 28, 12, 0, tzinfo=UTC),
           "board": [{"player_id": i, "player": n, "team": t, "position": "WR", "score": 90 - k, "market": "TD"} for k, (i, n, t) in enumerate(men)]}
    more = {"snapped": set(snapped), "run_catch": run_catch if run_catch is not None else (tds or {}), "unlinked": set(unlinked)}
    rows, check = T.build(2030, sources={"runs": [run], "calls": calls or {}, "nflverse": (GAMES, {G}, tds or {}, set(played), more)})
    return {r["player_id"]: r for r in rows}, check


def test_a_missing_link_is_said_and_is_not_did_not_dress():
    rows, check = _build({(G, "A1")}, unlinked={(G, "BBB", "nolink")})
    assert rows["B1"]["dressed"] is None and rows["B1"]["hit"] is None and rows["B1"]["dressed_note"] == T.NO_LINK_NOTE
    assert check["no_link"] == [(12, "Test Nolink")]
    assert rows["B2"]["dressed"] is False and "dressed_note" not in rows["B2"], "nobody of his name took a snap: he did not dress"


def test_a_missing_link_does_not_matter_when_something_else_proves_he_played():
    rows, check = _build({(G, "A1"), (G, "B1")}, unlinked={(G, "BBB", "nolink")})
    assert rows["B1"]["dressed"] is True and rows["B1"]["hit"] is False and check["no_link"] == []


def test_play_by_play_names_do_not_stand_in_for_the_snap_counts():
    rows, check = _build({(G, "A1")}, snapped=())
    assert rows == {} and check["no_snaps"] == [G], "a game with no snap counts yet still waits whole"


def test_a_called_mans_return_touchdown_does_not_refuse_the_season():
    calls = {(12, "A1"): {"role": "TOP", "espn_game_id": "1", "bot_result": "miss"}}
    rows, check = _build({(G, "A1")}, tds={(G, "A1"): 1}, run_catch={}, calls=calls)
    assert rows["A1"]["tds"] == 1 and rows["A1"]["hit"] is True
    assert check["disagree"] == [] and check["other_way"] == [(12, "Test Alpha")]
    _, check = _build({(G, "A1")}, tds={(G, "A1"): 1}, calls=calls)
    assert len(check["disagree"]) == 1, "a run or a catch the game calls missed is still a disagreement"


def test_the_writer_only_inserts_and_keeps_the_row_that_is_there(monkeypatch):
    sent = []

    class Done:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b""
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: (sent.append(req), Done())[1])
    T.insert([{"game_id": G, "player_id": "A1", "tds": 0, "dressed_note": "x"}, {"game_id": G, "player_id": "B1", "tds": 0}], "https://db.test", "k")
    assert len(sent) == 1 and sent[0].get_method() == "POST" and "ignore-duplicates" in sent[0].get_header("Prefer")
    assert json.loads(sent[0].data) == [{"game_id": G, "player_id": "A1", "tds": 0}, {"game_id": G, "player_id": "B1", "tds": 0}]
