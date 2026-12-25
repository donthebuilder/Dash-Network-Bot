"""nfl_opening_drive.py: touches on a club's first offensive drive.

TEST DATA throughout: made-up plays, made-up player ids, no network.

Run: PYTHONPATH=.:bots python3 -m pytest -q tests/test_nfl_opening_drive.py
"""
import json
import sys
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots" / "nfl"))
import nfl_opening_drive as OD  # noqa: E402

RB_A, WR_A, QB_A = "TEST-A-RB", "TEST-A-WR", "TEST-A-QB"
RB_B, WR_B = "TEST-B-RB", "TEST-B-WR"
SCHEMA = {"game_id": pl.String, "season_type": pl.String, "week": pl.Int64, "posteam": pl.String, "play_type": pl.String, "down": pl.Int64,
          "yardline_100": pl.Int64, "complete_pass": pl.Int64, "rusher_player_id": pl.String, "receiver_player_id": pl.String, "play_id": pl.Int64}


def play(team, kind, who=None, yl=60, caught=0, down=1):
    return {"posteam": team, "play_type": kind, "down": down, "yardline_100": yl, "complete_pass": caught,
            "rusher_player_id": who if kind in ("run", "qb_kneel") else None, "receiver_player_id": who if kind == "pass" else None}


def frame(*games, week=1, season_type="REG"):
    rows = [{**p, "game_id": f"TEST_{week:02d}_{gi}", "season_type": season_type, "week": week, "play_id": i}
            for gi, plays in enumerate(games) for i, p in enumerate(plays)]
    return pl.DataFrame(rows, schema=SCHEMA)


def men(*games):
    return OD.build(frame(*games), 2026)["players"]


KICKOFF_A = play("A", "kickoff", down=None)
KICKOFF_B = play("B", "kickoff", down=None)


def test_first_drive_of_both_clubs_and_nothing_after_it():
    got = men([
        KICKOFF_A, play("A", "run", RB_A), play("A", "pass", WR_A, caught=1), play("A", "pass", WR_A), play("A", "run", RB_A, yl=20),
        play("A", "field_goal", down=4),
        KICKOFF_B, play("B", "pass", WR_B, yl=21, caught=1), play("B", "run", RB_B, yl=5), play("B", "punt", down=4),
        play("A", "run", RB_A), play("A", "pass", WR_A, yl=8, caught=1),      # second drives: not counted
        play("B", "run", RB_B),
    ])
    assert got[RB_A] == {"games": 1, "chances": 2, "touches": 2, "targets": 0, "rz": 1}     # the 20 itself is in
    assert got[WR_A] == {"games": 1, "chances": 2, "touches": 1, "targets": 2, "rz": 0}     # one caught, one not
    assert got[WR_B] == {"games": 1, "chances": 1, "touches": 1, "targets": 1, "rz": 0}     # the 21 is out
    assert got[RB_B] == {"games": 1, "chances": 1, "touches": 1, "targets": 0, "rz": 1}


def test_an_incomplete_target_is_a_chance_and_not_a_touch():
    assert men([play("A", "pass", WR_A, yl=10)])[WR_A] == {"games": 1, "chances": 1, "touches": 0, "targets": 1, "rz": 0}


def test_kneel_downs_and_a_bare_kick_return_are_not_the_first_drive():
    got = men([
        KICKOFF_A, play("A", "qb_kneel", QB_A), play("B", "run", RB_B), play("B", "punt", down=4),
        KICKOFF_A, KICKOFF_B, play("A", "run", RB_A), play("B", "run", RB_B),
    ])
    assert got[RB_A]["touches"] == 1
    assert got[RB_B]["touches"] == 1
    assert got[QB_A] == {"games": 1, "chances": 0, "touches": 0, "targets": 0, "rz": 0}


def test_a_turnover_on_the_first_snap_is_the_whole_first_drive():
    got = men([play("A", "pass", WR_A), KICKOFF_A, play("B", "extra_point", down=None), KICKOFF_A, play("A", "run", RB_A)],
              [play("A", "run", RB_A), play("B", "run", RB_B), play("A", "run", RB_A)])
    assert got[WR_A] == {"games": 1, "chances": 1, "touches": 0, "targets": 1, "rz": 0}
    assert got[RB_A] == {"games": 2, "chances": 1, "touches": 1, "targets": 0, "rz": 0}     # game 1: his run came after the pick-six; game 2: the fumbled first run


def test_a_punt_ends_the_drive_even_when_the_same_club_keeps_the_ball():
    got = men([play("A", "run", RB_A), play("A", "punt", down=4), play("A", "run", RB_A), play("B", "run", RB_B)])
    assert got[RB_A]["touches"] == 1


def test_a_two_point_try_is_neither_a_chance_nor_a_touch():
    got = men([play("A", "run", RB_A, yl=3), play("A", "pass", WR_A, yl=2, caught=1, down=None), play("B", "run", RB_B)])
    assert got[WR_A] == {"games": 1, "chances": 0, "touches": 0, "targets": 0, "rz": 0}


def test_rows_are_put_in_order_and_only_the_regular_season_counts():
    late = frame([play("A", "run", RB_A), play("A", "punt", down=4), play("B", "run", RB_B), play("A", "run", WR_A)], week=2)
    post = frame([play("A", "run", RB_A)], week=19, season_type="POST")
    body = OD.build(pl.concat([post, late.reverse()]), 2026)
    assert body["through_week"] == 2
    assert body["players"][RB_A] == {"games": 1, "chances": 1, "touches": 1, "targets": 0, "rz": 0}
    assert body["players"][WR_A]["touches"] == 0


def test_the_file_its_shape_and_the_week_files_ids(tmp_path):
    week = {"players": [{"player_id": RB_A}, {"player_id": WR_A}]}             # TEST week file
    path = OD.write(2026, tmp_path, "nfl_", plays=frame([play("A", "run", RB_A), play("A", "pass", WR_A, caught=1)]))
    assert path.name == "nfl_opening_drive.json"
    body = json.loads(path.read_text())
    assert list(body) == ["season", "through_week", "built_at", "players"]
    assert body["season"] == 2026 and body["built_at"].endswith("Z")
    assert all(p["player_id"] in body["players"] for p in week["players"])


def test_no_plays_yet_writes_nothing(tmp_path):
    assert OD.write(2026, tmp_path, "nfl_", plays=frame()) is None
    assert list(tmp_path.iterdir()) == []


def test_the_publish_list_names_it_and_it_ships_plain():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sealed_data_od", ROOT / "bots" / "sealed_data.py")
    sealed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sealed)
    assert "\n  nfl_opening_drive.json\n" in (ROOT / ".github" / "scripts" / "publish_data.sh").read_text()
    assert sealed.seal_class("nfl_opening_drive.json") == "plain"
