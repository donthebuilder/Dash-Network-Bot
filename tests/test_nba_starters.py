"""Basketball's starting fives come from ESPN, and from our own start history before ESPN has them (bots/lineups.py nba_starters).

TEST DATA only: made-up men, made-up games, no network. Run: python3 tests/test_nba_starters.py  (or pytest)
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bots"))
import injury_status  # noqa: E402
import lineups as L  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-12-25"
CLUBS = {"NY": "18", "SA": "24"}                                    # ESPN's own codes for two clubs (the league writes NYK / SAS)
NAMES = {str(i): f"Test Man {chr(64 + i)}" for i in range(1, 9)}    # 1..8 = Test Man A..H
FIVE = ["1", "2", "3", "4", "5"]


def scoreboard(state="pre"):
    return {"events": [{"id": "900", "status": {"type": {"state": state}},
                        "competitions": [{"competitors": [{"team": {"abbreviation": a, "id": i}} for a, i in CLUBS.items()]}]}]}


def run(flagged=(), history=(), injuries=(), names=NAMES, down=False, fn="nba_starters", state="pre"):
    """nba_starters(DAY) on fake reads. `flagged` = ESPN's starters for both clubs; `history` = NY's past fives, newest first (SA has none)."""
    asked = []

    def get(url):
        asked.append(url)
        if down:
            raise ValueError("TEST: feed down")
        if "scoreboard" in url:
            return scoreboard(state)
        if "/competitors/" in url:
            return {"entries": [{"playerId": int(p), "starter": p in flagged} for p in NAMES]}
        if "/teams/" in url:
            return {"athletes": [{"id": k, "displayName": v} for k, v in names.items()]}
        raise AssertionError(url)

    def report(sport):
        return [{"name": n, "key": injury_status.key(n), "team": "NY", "status": s} for n, s in injuries]

    old = (L._get, L._nba_recent_starts, injury_status.fetch)
    L._get, injury_status.fetch = get, report
    L._nba_recent_starts = lambda day, teams: {t: list(history) if t == "NY" else [] for t in teams}
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            out = getattr(L, fn)(DAY)
    finally:
        L._get, L._nba_recent_starts, injury_status.fetch = old
    return out, err.getvalue(), asked


def men(*ids):
    return [NAMES[i] for i in ids]


def test_five_flagged_by_espn_is_confirmed_under_espn_codes():
    out, _, asked = run(flagged=FIVE, history=[["4", "5", "6", "7", "8"]] * 5, state="in")
    assert set(out) == {"NY", "SA"}
    assert out["NY"] == {"status": "Confirmed", "players": men(*FIVE), "game_status": 2}
    assert all("espn.com" in u for u in asked)


def test_a_partial_five_is_not_confirmed():
    out, _, _ = run(flagged=FIVE[:4])
    assert out == {}


def test_not_in_yet_is_expected_from_the_last_five_games():
    hist = [["1", "2", "3", "4", "6"], FIVE, FIVE, FIVE, ["1", "2", "3", "7", "5"]]
    out, _, _ = run(history=hist)
    assert out["NY"]["status"] == "Expected" and out["NY"]["game_status"] == 1
    assert sorted(out["NY"]["players"]) == men(*FIVE)


def test_a_man_ruled_out_gives_his_spot_to_the_next_most_frequent():
    hist = [["1", "2", "3", "4", "6"], ["1", "2", "3", "4", "6"], FIVE, FIVE, ["1", "2", "3", "7", "5"]]
    for word in ("Out", "Doubtful", "Injured Reserve"):
        out, _, _ = run(history=hist, injuries=[("Test Man A", word)])
        assert sorted(out["NY"]["players"]) == men("2", "3", "4", "5", "6"), word


def test_a_day_to_day_man_stays_in_the_estimate_but_the_estimate_keeps_nobody():
    out, _, _ = run(history=[FIVE] * 5, injuries=[("Test Man A", "Day-To-Day")])
    assert "Test Man A" in out["NY"]["players"]
    # the boards keep a day-to-day man only for a CONFIRMED five
    assert "lineups.nba_confirmed(day)" in (ROOT / "bots/nba_live.py").read_text()
    assert 'real[ab]["status"] == "Confirmed"' in (ROOT / "bots/nba_first_live.py").read_text()


def test_a_tie_goes_to_the_more_recent_starter():
    hist = [["1", "2", "3", "4", "6"], ["1", "2", "3", "4", "6"], ["1", "2", "3", "4", "5"], ["1", "2", "3", "4", "5"]]
    out, _, _ = run(history=hist)
    assert sorted(out["NY"]["players"]) == men("1", "2", "3", "4", "6")


def test_a_man_who_left_the_club_is_not_expected():
    out, _, _ = run(history=[FIVE, FIVE, ["6", "2", "3", "4", "5"]], names={k: v for k, v in NAMES.items() if k != "1"})
    assert sorted(out["NY"]["players"]) == men("2", "3", "4", "5", "6")


def test_thin_history_is_no_entry():
    out, _, _ = run(history=[FIVE] * 2)
    assert out == {}


def test_espn_down_is_empty_and_said_once():
    for fn in ("nba_starters", "nba_confirmed"):
        out, err, _ = run(down=True, fn=fn)
        assert out == {} and len(err.strip().splitlines()) == 1 and "ESPN" in err, fn


def test_the_first_seen_log_reads_only_confirmed_fives():
    out, _, _ = run(history=[FIVE] * 5, fn="nba_confirmed")
    assert out == {}
    assert "lineups.nba_confirmed(d)" in (ROOT / "bots/lineup_first_seen.py").read_text()


def test_history_is_read_from_the_cache_newest_first_and_stops_at_five():
    import buckets_backtest as bb
    old = (L.NBA_CACHE, bb.get)
    with tempfile.TemporaryDirectory() as d:
        L.NBA_CACHE = Path(d)
        bb.get = lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing cached is downloaded"))
        for n in range(1, L.NBA_LOOKBACK_DAYS + 1):                  # TEST games: NY plays every day, its fifth man is the day's number
            day = f"2026-12-{25 - n:02d}"
            (Path(d) / f"day_{day}.json").write_text(json.dumps([str(n)]))
            (Path(d) / f"box{bb.BOX_VERSION}_{n}.json").write_text(json.dumps({"id": str(n), "date": day, "teams": [{"abbr": "NY"}, {"abbr": "SA"}]}))
            (Path(d) / f"first_{n}.json").write_text(json.dumps({"starters": {"NY": ["1", "2", "3", "4", str(100 + n)], "SA": []}}))
        try:
            got = L._nba_recent_starts(DAY, {"NY"})
        finally:
            L.NBA_CACHE, bb.get = old
    assert [g[4] for g in got["NY"]] == ["101", "102", "103", "104", "105"]


def test_the_only_basketball_starters_feed_is_espn():
    pat = re.compile(r"https?://[a-z.]*nba\.com")
    assert [p.name for p in (ROOT / "bots").rglob("*.py") if pat.search(p.read_text(errors="ignore"))] == []


if __name__ == "__main__":
    n = 0
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v(); n += 1
    print(f"{n}/{n} checks passed")
