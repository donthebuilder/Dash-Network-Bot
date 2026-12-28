"""The playoffs in the football files (2026-12-28): their own weeks (19-22) under the season they end, and never inside a season total.

TEST DATA only: every name, id, club and game below is made up. No network.

Run: python3 -m pytest tests/test_nfl_playoffs.py -q
"""
import datetime as dt
import json
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bots" / "nfl"))
import nfl_espn  # noqa: E402
import nfl_game_calls as gc  # noqa: E402
import nfl_gamelog as gl  # noqa: E402
import nfl_shadow  # noqa: E402
import nfl_td_log as T  # noqa: E402
import nflreadpy as nfl  # noqa: E402


# ── ESPN's list ──────────────────────────────────────────────────────────────

def _espn(monkeypatch, number, home="AAA", away="BBB", time_valid=True):
    ev = {"id": "1", "date": "2099-01-16T05:00Z", "status": {"type": {"state": "pre"}},
          "competitions": [{"timeValid": time_valid, "competitors": [{"homeAway": "home", "team": {"abbreviation": home}},
                                                                     {"homeAway": "away", "team": {"abbreviation": away}}]}]}
    body = {"week": {"number": number}, "events": [ev]}
    monkeypatch.setattr(nfl_espn.requests, "get", lambda *a, **k: type("R", (), {"ok": True, "json": staticmethod(lambda: body)}))


def test_a_playoff_game_carries_our_week_and_never_espns(monkeypatch):
    for ours, espn in {19: 1, 20: 2, 21: 3, 22: 5}.items():
        _espn(monkeypatch, espn)
        g = nfl_espn.fetch(seasontype=3, week=espn, year=2098)[0]
        assert (g["week"], g["season_type"]) == (ours, 3)
    _espn(monkeypatch, 4)
    assert nfl_espn.fetch(seasontype=3)[0]["week"] is None, "the Pro Bowl is not Week 4"
    _espn(monkeypatch, 1)
    assert nfl_espn.fetch(seasontype=2)[0]["week"] == 1, "the regular season is as it was"


def test_a_kickoff_with_no_time_says_so_and_unknown_clubs_are_left_out(monkeypatch):
    _espn(monkeypatch, 1, home="TBD", away="TBD", time_valid=False)
    games = nfl_espn.fetch(seasontype=3, week=1)
    assert games[0]["time_tbd"] is True and nfl_espn.named_games(games) == []
    _espn(monkeypatch, 1)
    games = nfl_espn.fetch(seasontype=3, week=1)
    assert games[0]["time_tbd"] is False and nfl_espn.named_games(games) == games


def test_the_season_and_the_week_from_a_date():
    d = dt.date
    assert [nfl_espn.season_of(x) for x in (d(2026, 12, 31), d(2027, 1, 1), d(2027, 2, 14), d(2027, 9, 9))] == [2026, 2026, 2026, 2027]
    want = {d(2026, 9, 10): 1, d(2027, 1, 4): 17, d(2027, 1, 10): 18, d(2027, 1, 16): 19, d(2027, 1, 24): 20, d(2027, 1, 31): 21, d(2027, 2, 14): 22}
    assert {x: nfl_espn.week_from_date(2026, x) for x in want} == want
    assert [nfl_espn.week_label(w) for w in (18, 19, 22)] == ["Week 18", "Wild Card", "Super Bowl"]


# ── the touchdown log ────────────────────────────────────────────────────────

def test_the_touchdown_log_grades_a_playoff_game_under_its_own_week(monkeypatch):
    sched = pl.DataFrame({"season": [2098] * 3, "game_type": ["REG", "WC", "PRE"], "week": [18, 19, 1], "game_id": ["G18", "G19", "GP"],
                          "gameday": ["2099-01-04", "2099-01-10", "2098-08-10"], "gametime": ["13:00", "16:30", "19:00"],
                          "home_team": ["AAA"] * 3, "away_team": ["BBB"] * 3})
    # touchdown log columns only; the man scores once in each
    pbp = pl.DataFrame({"game_id": ["G18", "G19"], "season_type": ["REG", "POST"], "touchdown": [1, 1], "td_player_id": ["P1", "P1"],
                        "play_type": ["run", "run"], "rusher_player_id": ["P1", "P1"], "receiver_player_id": [None, None]},
                       schema_overrides={"receiver_player_id": pl.String})
    snaps = pl.DataFrame({"game_id": ["G18", "G19"], "game_type": ["REG", "WC"], "pfr_player_id": ["X1", "X1"], "player": ["Test One"] * 2,
                          "team": ["AAA"] * 2, "offense_snaps": [40, 41]})
    stats = pl.DataFrame({"season_type": ["REG", "POST"], "week": [18, 19], "team": ["AAA", "AAA"], "player_id": ["P1", "P2"]})
    monkeypatch.setattr(nfl, "load_schedules", lambda *a, **k: sched)
    monkeypatch.setattr(nfl, "load_pbp", lambda *a, **k: pbp)
    monkeypatch.setattr(nfl, "load_snap_counts", lambda *a, **k: snaps)
    monkeypatch.setattr(nfl, "load_player_stats", lambda *a, **k: stats)
    monkeypatch.setattr(nfl, "load_players", lambda *a, **k: pl.DataFrame({"pfr_id": ["X1"], "gsis_id": ["P1"]}))
    src = T.nflverse(2098)
    assert {g["game_id"] for g in src[0]} == {"G18", "G19"}, "preseason stays out"
    board = [{"player_id": p, "player": f"Test {p}", "team": "AAA", "position": "RB", "score": s} for p, s in (("P1", 90), ("P2", 80), ("P3", 70))]
    runs = [{"run_id": f"r{w}", "week": w, "generated_at": dt.datetime(2099, 1, day, tzinfo=dt.timezone.utc), "board": board} for w, day in ((18, 4), (19, 10))]
    rows, check = T.build(2098, sources={"runs": runs, "calls": {}, "nflverse": src})
    wc = {r["player_id"]: r for r in rows if r["game_id"] == "G19"}
    assert {(r["season"], r["week"]) for r in wc.values()} == {(2098, 19)}
    assert (wc["P1"]["tds"], wc["P1"]["hit"]) == (1, True)
    assert (wc["P2"]["dressed"], wc["P2"]["hit"]) == (True, False), "his line in the playoff stats proves he played"
    assert (wc["P3"]["dressed"], wc["P3"]["hit"]) == (False, None)
    assert check["disagree"] == [] and {r["week"] for r in rows} == {18, 19}


def test_a_run_with_no_rows_does_not_write_an_empty_log(monkeypatch, tmp_path):
    out = tmp_path / "log.jsonl"
    monkeypatch.setattr(sys, "argv", ["nfl_td_log.py", "--season", "2098", "--out", str(out)])
    empty = {"called": 0, "agree": 0, **{k: [] for k in ("disagree", "pending", "held_games", "no_snaps", "no_link", "other_way")}}
    monkeypatch.setattr(T, "build", lambda *a: ([], empty))
    assert T.main() == 0 and not out.exists()


# ── the game logs ────────────────────────────────────────────────────────────

def _stats(rows):
    return pl.DataFrame([{"player_id": p, "player_display_name": f"Test {p}", "position": "RB", "team": "AAA", "opponent_team": "BBB", "week": w,
                          "season_type": t, "rushing_tds": td, "receiving_tds": 0, "rushing_yards": 50, "carries": 10} for p, w, t, td in rows])


def test_playoff_games_have_their_own_list_and_change_no_season_number(monkeypatch):
    reg = [("P1", w, "REG", 1 if w == 16 else 0) for w in (15, 16, 17, 18)] + [("P2", w, "REG", 0) for w in (16, 17, 18)]
    post = [("P1", 19, "POST", 2), ("P1", 20, "POST", 0), ("P9", 19, "POST", 1)]
    sched = pl.DataFrame({"game_type": ["REG", "WC"], "week": [18, 19], "gameday": ["2099-01-04", "2099-01-10"], "weekday": ["Sunday", "Saturday"],
                          "location": ["Home"] * 2, "home_team": ["AAA"] * 2, "away_team": ["BBB"] * 2, "home_score": [20, 24], "away_score": [10, 27]})
    monkeypatch.setattr(gl.nfl, "load_schedules", lambda **k: sched)
    import nfl_features
    monkeypatch.setattr(nfl_features, "usage", lambda s: (_ for _ in ()).throw(RuntimeError("TEST: no play-by-play")))

    def built(rows):
        monkeypatch.setattr(gl.nfl, "load_player_stats", lambda **k: _stats(rows))
        for f in (gl._sched, gl._weekly, gl._sched_post, gl._weekly_post):
            f.cache_clear()
        return gl.build([2098])
    try:
        before, now = built(reg), built(reg + post)
    finally:
        for f in (gl._sched, gl._weekly, gl._sched_post, gl._weekly_post):
            f.cache_clear()
    assert {k: {"log": v["log"], "rates": v["rates"]} for k, v in now.items()} == before, "a season number moved"
    assert [(g["s"], g["w"], g["g_td"]) for g in now["P1"]["post"]] == [(2098, 19, 2.0), (2098, 20, 0.0)]
    assert now["P1"]["post"][0]["d"] == "2099-01-10" and now["P1"]["post"][0]["r"] == "L"
    assert "post" not in now["P2"] and all("post" not in v for v in before.values()), "absent, never an empty list"


# ── the game calls' record, and the shadow grade ─────────────────────────────

def test_the_season_record_of_the_calls_stops_at_week_18(tmp_path):
    def week(w, hit, miss):
        games = [{"status": "graded", "calls": [{"role": "TOP", "slate_rank": 1, "result": r}]} for r in ["hit"] * hit + ["miss"] * miss]
        (tmp_path / f"nfl_game_calls_graded_2098_w{w:02d}.json").write_text(json.dumps({"week": w, "games": games, "summary": gc.summarize(games)}))
    week(17, 3, 1); week(18, 2, 2)
    before = gc.season_totals(tmp_path, 2098, now=dt.datetime(2099, 1, 5, tzinfo=dt.timezone.utc))
    assert before["top"] == {"n": 8, "hit": 5, "void": 0} and "postseason" not in before
    week(19, 1, 5)
    now = gc.season_totals(tmp_path, 2098, now=dt.datetime(2099, 1, 5, tzinfo=dt.timezone.utc))
    assert now["top"] == before["top"] and now["bands"] == before["bands"] and now["games"] == 8
    assert now["postseason"]["top"] == {"n": 6, "hit": 1, "void": 0} and [w["week"] for w in now["weeks"]] == [17, 18, 19]


def test_the_shadow_grade_finds_a_playoff_games_longest_catch(monkeypatch, tmp_path):
    import nfl_features
    import nfl_first
    (tmp_path / "shadow_nfl_2098_w19.json").write_text(json.dumps({"teams": {"AAA": {"rows": [{"pid": "P1", "opp": "BBB", "p_lane": {"long_rec": 0.5}}]}}}))
    pbp = pl.DataFrame({"season_type": ["POST"], "week": [19], "complete_pass": [1], "receiver_player_id": ["P1"], "yards_gained": [44]})
    monkeypatch.setattr(nfl, "load_player_stats", lambda **k: _stats([("P1", 19, "POST", 0)]))
    monkeypatch.setattr(nfl_features, "_pbp", lambda s: pbp)
    monkeypatch.setattr(nfl_first, "pbp_facts", lambda s: ({}, {}))
    nfl_shadow.grade(2098, 19, tmp_path)
    r = json.loads((tmp_path / "shadow_nfl_2098_w19.json").read_text())["teams"]["AAA"]["rows"][0]
    assert r["stats"]["long_rec"] == 44 and r["lane_y"] == {"long_rec": 1}, "without it every playoff catch of 25 yards reads as a miss"
