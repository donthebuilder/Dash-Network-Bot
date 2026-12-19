"""THE ONE PICKER, ONE VOICE WITH THE SITE (2026-12-18: "make sure that the bot is updated like this too for each sport").

tests/fixtures/picker_cases.json is BYTE-IDENTICAL to the site repo's scripts/fixtures/picker-cases.json; the site runs every case through
lib/calledPicker.js (scripts/check-picker-cases.mjs), this runs every case through bots/called_picker.py. A case changes in BOTH repos in the
same sitting, and both pin the file's sha256. Every name is TEST data. Also holds the football pick card's one rung a club a market.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots"))
sys.path.insert(0, str(ROOT / "bots" / "nfl"))
import called_picker as cp  # noqa: E402
import nfl_picks  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "picker_cases.json"
PINNED = "1ea0a1282d08b3b736b9ccb781cbc042d02dc407e9a471f6a297e3fdfe2dbea3"
DOC = json.loads(FIXTURE.read_text())


def test_the_case_table_is_the_pinned_one():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == PINNED, "picker_cases.json changed: change the site's copy and both pins together"


def test_the_rule_and_the_switch_date_are_the_tables():
    assert DOC["rule"] == cp.RULE and DOC["from"] == cp.PICKER_FROM
    wrong = [d for d in DOC["days"] if cp.picker_on(d["day"]) != d["on"]]
    assert wrong == []


def test_every_sports_lane_folds_are_the_tables():
    assert DOC["folds"] == cp.LANE_FOLDS


def test_every_case_is_one_pick_a_team_a_lane():
    bad = []
    for c in DOC["cases"]:
        got = [f"{e['id']}|{cp.lane_key(c['sport'], e['lane'])}" for e in cp.team_lane_picks(c["entries"], c["sport"])]
        if got != c["expect"]:
            bad.append((c["id"], got, c["expect"]))
    assert bad == []
    assert sorted({c["sport"] for c in DOC["cases"]}) == sorted(cp.LANE_FOLDS)


def test_baseballs_roles_map_to_its_four_lanes():
    assert cp.MLB_ROLE_LANE == {"TOP": "HR", "HR": "HR", "HIT": "HIT", "HRR": "HRR", "CONTACT": "TB"}
    # what the opening-day role map must give: one home-run pick a TEAM (TOP first), one hit pick, one H+R+RBI pick, one total-bases pick
    rows = [("TEST_a", "AAA", "TOP"), ("TEST_b", "AAA", "HR"), ("TEST_c", "BBB", "HR"), ("TEST_d", "BBB", "HIT"), ("TEST_e", "BBB", "HIT"), ("TEST_f", "AAA", "CONTACT")]
    entries = [{"id": i, "team": t, "game": "g1", "lane": cp.MLB_ROLE_LANE[r]} for i, t, r in rows]
    assert [(e["id"], e["lane"]) for e in cp.team_lane_picks(entries)] == [("TEST_a", "HR"), ("TEST_c", "HR"), ("TEST_d", "HIT"), ("TEST_f", "TB")]


def _row(pid, team, td, low=False):
    return {"player_id": pid, "name": pid, "team": team, "opp": "ZZZ", "position": "RB", "scores": {"TD": td}, "low_sample": low}


def test_the_card_week_switch():
    assert cp.CARD_FROM == (2026, 16) and cp.CARD_RULE == "card-one-a-club-v1"
    assert not cp.card_one_a_club(2026, 15) and cp.card_one_a_club(2026, 16) and cp.card_one_a_club(2027, 1)
    assert not cp.card_one_a_club(None, None) and not cp.card_one_a_club("x", 3)


def test_the_pick_card_holds_one_rung_a_club_a_market_from_the_switch():
    rows = [_row("A1", "AAA", 90), _row("A2", "AAA", 85), _row("B1", "BBB", 80), _row("C1", "CCC", 70), _row("D1", "DDD", 60), _row("E1", "EEE", 50), _row("F1", "FFF", 40)]
    old = [r["player_id"] for r in nfl_picks.build(rows)["TD"]["rungs"]]
    assert old == ["A1", "A2", "B1", "C1", "D1"], "before the switch the ladder is the slate's top five, as it was"
    new = nfl_picks.build(rows, one_a_club=True)["TD"]["rungs"]
    assert [r["player_id"] for r in new] == ["A1", "B1", "C1", "D1", "E1"], "a club's second man gives his rung to the next man"
    assert [r["rank"] for r in new] == [1, 2, 3, 4, 5]
    assert len({r["team"] for r in new}) == 5


def test_the_cap_never_leaves_the_ladder_short_when_men_are_there():
    # five solid rows from two clubs, plus thin rows from other clubs: the thin ones fill, flagged, rather than a short ladder
    rows = [_row("A1", "AAA", 90), _row("A2", "AAA", 85), _row("A3", "AAA", 80), _row("B1", "BBB", 75), _row("B2", "BBB", 70), _row("C1", "CCC", 60, True), _row("D1", "DDD", 55, True), _row("E1", "EEE", 50, True)]
    new = nfl_picks.build(rows, one_a_club=True)["TD"]["rungs"]
    assert [r["player_id"] for r in new] == ["A1", "B1", "C1", "D1", "E1"]
    assert [r["low_sample"] for r in new] == [False, False, True, True, True]
    # with only two clubs on the slate the ladder is two rungs, never two men from one club
    two = nfl_picks.build(rows[:5], one_a_club=True)["TD"]["rungs"]
    assert [r["player_id"] for r in two] == ["A1", "B1"]


def test_a_thin_man_never_takes_his_clubs_rung_from_its_solid_man():
    # three clubs with a solid man, and club AAA also has a low-sample man with the best score on the slate (a short slate: a title weekend)
    rows = [_row("A1", "AAA", 90), _row("AX", "AAA", 99, True), _row("B1", "BBB", 80), _row("C1", "CCC", 70), _row("D9", "DDD", 60, True)]
    new = nfl_picks.build(rows, one_a_club=True)["TD"]["rungs"]
    assert [r["player_id"] for r in new] == ["A1", "B1", "C1", "D9"], "AAA keeps its solid man; the thin man of a club with nobody else fills the ladder"
    assert [r["low_sample"] for r in new] == [False, False, False, True]


def test_the_shadow_ladder_takes_the_same_cap():
    rows = [_row("A1", "AAA", 90), _row("A2", "AAA", 85), _row("B1", "BBB", 80)]
    sc = {"A1": {"score": 90.0}, "A2": {"score": 85.0}, "B1": {"score": 80.0}}
    assert [r["player_id"] for r in nfl_picks.shadow_ladder(rows, sc)] == ["A1", "A2", "B1"]
    assert [r["player_id"] for r in nfl_picks.shadow_ladder(rows, sc, one_a_club=True)] == ["A1", "B1"]


def test_every_builder_of_the_card_asks_the_week():
    bot = (ROOT / "bots" / "nfl" / "nfl_bot.py").read_text()
    assert "one_a_club=called_picker.card_one_a_club(a.season, a.week)" in bot
    assert '"card_rule": called_picker.CARD_RULE if called_picker.card_one_a_club(a.season, a.week) else None' in bot
    regrade = (ROOT / "bots" / "nfl" / "nfl_regrade.py").read_text()
    assert regrade.count("one_a_club=called_picker.card_one_a_club(season, week)") == 2, "a rebuilt week takes its own week's rule"


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
