"""BASEBALL'S WHOLE-BOARD TIERS, ONE VOICE WITH THE SITE (2026-12-19).

tests/fixtures/mlb_tier_cases.json is BYTE-IDENTICAL to the site repo's scripts/fixtures/mlb-tier-cases.json; the site runs every case through
lib/mlb/tiers.js (scripts/check-mlb-tiers.mjs), this runs every case through bots/mlb_tiers.py. A case changes in BOTH repos in the same sitting,
the site first, and both pin the file's sha256. Every name is TEST data.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots"))
import mlb_tiers as mt  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "mlb_tier_cases.json"
PINNED = "141a7aeba6b431d1cff11cf825622c22043299a3f57d7ad298a195c87ce143a2"
DOC = json.loads(FIXTURE.read_text())
LANE_ORDER = {l: i for i, l in enumerate(mt.MLB_LANES)}


def test_the_case_table_is_the_pinned_one():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == PINNED, "mlb_tier_cases.json changed: change the site's copy and both pins together"


def test_every_case_is_the_tables_tier():
    bad = [(c["id"], mt.tiers_of(c["input"]), c["expect"]) for c in DOC["cases"] if mt.tiers_of(c["input"]) != c["expect"]]
    assert bad == []
    assert len(DOC["cases"]) == 22


def _norm(picks):
    return sorted(({"team": p["team"], "lane": p["lane"], "id": p["id"], "tier": p["tier"]} for p in picks),
                  key=lambda p: (p["team"], p["id"], LANE_ORDER[p["lane"]]))


def test_every_team_case_is_one_pick_a_team_a_lane():
    for c in DOC["team_cases"]:
        assert _norm(mt.team_picks(c["rows"])) == _norm(c["expect"]), c["id"]


def test_the_answer_never_depends_on_the_order_rows_come_in():
    for c in DOC["team_cases"]:
        a = _norm(mt.team_picks(c["rows"]))
        assert a == _norm(mt.team_picks(list(reversed(c["rows"]))))


def test_an_unknown_never_passes_a_part_and_a_row_with_no_id_or_team_is_never_a_pick():
    assert mt.tier_in("HIT", {"spot": 2, "b_avg": 0.3})[0] is None
    assert mt.tiers_of({}) == {"HR": None, "HIT": None, "HRR": None, "TB": None}
    assert mt.team_picks([{"id": None, "team": "AAA"}, {"id": "x"}, "junk", None]) == []
    # NaN, "" and strings that are not numbers are unknown too
    assert mt.num(float("nan")) is None and mt.num("") is None and mt.num("x") is None and mt.num(True) is None and mt.num("0.3") == 0.3


def test_the_order_inside_a_team_for_each_lane():
    base = dict(spot=2, o_hr=0.06, bl_hh=0.5, b_avg=0.27, b_k=0.18, p_k=0.2, p_h=0.22, p_gb=0.4, opp_rapg=4.6, park_pre=2.5, m_hr=0.2, mix_real=True)
    rows = [dict(base, id="b", team="T", game="g", o_hr=0.08, p_gb=0.40, spot=3, b_avg=0.30, bl_hh=0.50),
            dict(base, id="a", team="T", game="g", o_hr=0.08, p_gb=0.30, spot=3, b_avg=0.30, bl_hh=0.50),
            dict(base, id="c", team="T", game="g", o_hr=0.07, p_gb=0.20, spot=1, b_avg=0.28, bl_hh=0.55)]
    got = {p["lane"]: p["id"] for p in mt.team_picks(rows)}
    assert got == {"HR": "a", "HIT": "a", "HRR": "c", "TB": "c"}   # HR: o_hr then lower p_gb; HIT: avg then id; HRR: lowest spot; TB: hard-hit


def test_a_tier_one_man_beats_a_better_tier_two_man_and_nobody_is_no_pick():
    base = dict(spot=2, o_hr=0.06, bl_hh=0.5, b_avg=0.27, b_k=0.18, p_k=0.2, p_h=0.22, p_gb=0.4, opp_rapg=4.6, park_pre=2.5, m_hr=0.2, mix_real=True)
    t1 = dict(base, id="t1", team="T", game="g", o_hr=0.056)
    t2 = dict(base, id="t2", team="T", game="g", o_hr=0.12, park_pre=2.0)   # fails only park: HR tier 2
    assert mt.tier_in("HR", t2)[0] == 2
    assert [p["id"] for p in mt.team_picks([t2, t1]) if p["lane"] == "HR"] == ["t1"]
    assert [p["id"] for p in mt.team_picks([t2]) if p["lane"] == "HR"] == ["t2"]
    none = dict(base, id="n", team="T", game="g", spot=8)
    assert mt.team_picks([none]) == []


def test_the_records_match_the_deep_dive():
    assert mt.MLB_TIER_RECORDS["HR"][1] == (398, 1853, (295, 1319))
    assert mt.MLB_TIER_RECORDS["TB"][2][:2] == (1319, 3206)
    assert mt.RULE == "mlb-tier-picks-v1" and mt.MLB_LANES == ("HR", "HIT", "HRR", "TB")
