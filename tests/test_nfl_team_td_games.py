"""nfl_team_td_games.py: every club's touchdowns a game, and nfl_logs.json unchanged beside it.

TEST DATA only (made-up clubs AAA / BBB / CCC / DDD and made-up men), no network.
Run: PYTHONPATH=.:bots python3 -m pytest -q tests/test_nfl_team_td_games.py
"""
import argparse
import hashlib
import json
import sys
import textwrap
from pathlib import Path

import polars as pl
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bots"))
sys.path.insert(0, str(ROOT / "bots" / "nfl"))
import nfl_features  # noqa: E402
import nfl_gamelog as GL  # noqa: E402
import nfl_team_td_games as T  # noqa: E402
import sealed_data as sealed  # noqa: E402

# nfl_logs.json as main wrote it on this fixture BEFORE the club file existed (commit 02e4ed34a, the same block of nfl_bot.py).
# 2027-01-01: re-pinned for the one added log field, g_int. With it taken out again the file hashes to the old pin (2f757f58...), so nothing else moved.
LOGS_SHA256 = "d97df8b5669058376a99157d5b46ae430951780473ea3f1295b9cc4362b20c69"

COLS = ["player_id", "player_display_name", "position", "team", "opponent_team", "week", "season_type", "rushing_tds", "receiving_tds",
        "passing_tds", "special_teams_tds", "def_tds", "fumble_recovery_tds", "rushing_yards", "receiving_yards", "receptions", "carries",
        "targets", "passing_yards", "fg_made", "pat_made"]


def man(pid, tm, opp, wk, ru=0, rec=0, pas=0, st=0, de=0, fu=0, yds=10.0):
    return [pid, f"TEST {pid}", "RB", tm, opp, wk, "REG", ru, rec, pas, st, de, fu, yds, yds, 2, 5, 3, 0.0, 0, 0]


SEASON = {
    2098: [man("t1", "AAA", "BBB", w, ru=1) for w in (1, 2)] + [man("gone", "AAA", "BBB", w, rec=2) for w in (1, 2)]
          + [man("t2", "BBB", "AAA", w, pas=1) for w in (1, 2)],
    # week 1: `two` has two games in all, `off` is not on the slate; the logs lose both. CCC / DDD are on their bye this week: no man on the slate.
    2099: [man("t1", "AAA", "BBB", 1, ru=1, rec=1), man("two", "AAA", "BBB", 1, rec=1), man("off", "AAA", "BBB", 1, st=1),
           man("qb", "AAA", "BBB", 1, pas=2), man("t2", "BBB", "AAA", 1, de=1, fu=1),
           man("c1", "CCC", "DDD", 1, ru=3), man("d1", "DDD", "CCC", 1),
           man("t1", "AAA", "CCC", 2), man("two", "AAA", "CCC", 2, ru=1), man("c1", "CCC", "AAA", 2, ru=None, rec=1)],
}
SCHED = pl.DataFrame({"game_id": ["T1"], "game_type": ["REG"], "week": [1], "gameday": ["2099-09-03"], "weekday": ["Thursday"], "location": ["Home"],
                      "home_team": ["BBB"], "away_team": ["AAA"], "home_score": [10], "away_score": [20], "home_rest": [7], "away_rest": [7],
                      "roof": ["dome"], "surface": ["grass"]})


def weekly(season):
    if season not in SEASON:
        raise ConnectionError("TEST: no such season")
    return pl.DataFrame(SEASON[season], schema=COLS, orient="row", infer_schema_length=None)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise ConnectionError("TEST: no play-by-play")
    monkeypatch.setattr(GL, "_weekly", weekly)
    monkeypatch.setattr(GL, "_sched", lambda season: SCHED)
    monkeypatch.setattr(GL, "_weekly_post", refuse)      # the playoff half of the same download (2026-12-28)
    monkeypatch.setattr(nfl_features, "usage", refuse)


def run_bot_block(out, prefix="nfl_"):
    """The real lines of nfl_bot.py that write the logs file, and whatever now follows them, run on the fixture."""
    src = (ROOT / "bots" / "nfl" / "nfl_bot.py").read_text()
    block = src[src.index("    # Game logs, for the hit-rate chart."):src.index("    # SIGNAL FLAGS (B10(b)/(e), 2026-09-16)")]
    env = {"json": json, "nfl_gamelog": GL, "out": Path(out), "stat_season": 2099, "a": argparse.Namespace(season=2099, prefix=prefix),
           "payload": {"season": 2099, "players": [{"player_id": "t1"}, {"player_id": "t2"}, {"player_id": "two"}]}}
    exec(compile(textwrap.dedent(block), "nfl_bot.py:logs", "exec"), env)


def row(body, s, w, tm):
    return next(r for r in body["rows"] if (r["s"], r["w"], r["tm"]) == (s, w, tm))


def test_logs_file_is_byte_for_byte_what_it_was(tmp_path):
    run_bot_block(tmp_path)
    assert hashlib.sha256((tmp_path / "nfl_logs.json").read_bytes()).hexdigest() == LOGS_SHA256
    assert set(json.loads((tmp_path / "nfl_logs.json").read_text())["logs"]) == {"t1", "t2"}
    assert (tmp_path / "nfl_team_td_games.json").exists()


def test_a_failure_in_the_club_file_leaves_the_logs_alone(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("TEST")
    monkeypatch.setattr(T, "write", boom)
    run_bot_block(tmp_path)
    assert hashlib.sha256((tmp_path / "nfl_logs.json").read_bytes()).hexdigest() == LOGS_SHA256


def test_counts_every_man_not_only_the_slate():
    b = T.build(2099)
    assert row(b, 2099, 1, "AAA") == {"s": 2099, "w": 1, "tm": "AAA", "opp": "BBB", "td": 3, "st": 1, "def": 0, "fum": 0}   # the thrower's 2 are the catches
    assert row(b, 2099, 1, "BBB") == {"s": 2099, "w": 1, "tm": "BBB", "opp": "AAA", "td": 0, "st": 0, "def": 1, "fum": 1}
    assert row(b, 2099, 1, "CCC")["td"] == 3 and row(b, 2099, 1, "DDD")["td"] == 0   # a club on its bye now; a shut-out is a real zero
    assert row(b, 2099, 2, "CCC")["td"] == 1   # an empty cell is not a crash
    assert row(b, 2098, 1, "AAA")["td"] == 3   # a man who has since left


def test_one_row_a_club_a_game_oldest_first():
    b = T.build(2099)
    keys = [(r["s"], r["w"], r["tm"]) for r in b["rows"]]
    assert keys == sorted(set(keys)) and b["seasons"] == {"2098": 4, "2099": 6} and b["season"] == 2099


def test_a_missing_column_is_absent_never_zero():
    r = T.season_rows(weekly(2099).drop("def_tds"), 2099)[0]
    assert "def" not in r and "st" in r


def test_a_season_not_open_yet_is_not_listed_and_half_a_file_is_not_written(tmp_path):
    assert T.build(2100)["seasons"] == {"2099": 6}          # August: last season only
    assert T.write(2100, tmp_path) is not None
    assert T.write(2098, tmp_path / "none") is None          # last season unread: nothing written


def test_next_weeks_build_does_not_write_it(tmp_path):
    run_bot_block(tmp_path, prefix="nfl_next_")
    assert [p.name for p in tmp_path.iterdir()] == ["nfl_next_logs.json"]


def test_published_and_plain():
    assert "\n  nfl_team_td_games.json\n" in (ROOT / ".github" / "scripts" / "publish_data.sh").read_text()
    assert sealed.seal_class("nfl_team_td_games.json") == "plain"
    assert r"nfl_team_td_games\.json" in (ROOT / ".github" / "scripts" / "seal_data.sh").read_text()
