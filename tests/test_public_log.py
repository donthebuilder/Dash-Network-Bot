"""THE RUN LOG IS PUBLIC (2026-11-29, the site's leak review). TEST data only.

The repo is public, so a workflow's log is readable by anyone signed in to GitHub. The pick card is sealed on the data
branch; its terminal summary must not print the same men into the log of a public run.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bots" / "nfl"))
sys.path.insert(0, str(ROOT / "bots"))

import nfl_picks  # noqa: E402

CARD = {"TD": {"label": "Anytime TD", "bar": 1, "edge": None, "rungs": [
    {"rank": 1, "score": 78.6, "grade": "A+", "name": "Test Runner", "position": "RB", "team": "AAA", "opp": "BBB",
     "questionable": False, "low_sample": True, "carryover": False},
]}}


def test_public_run_prints_the_slot_not_the_man():
    out = nfl_picks.summary(CARD, public=True)
    assert "Test Runner" not in out and "78.6" not in out and "AAA" not in out
    assert "1. RB" in out and "~" in out          # the slot, the position and the low-sample flag are enough to debug with


def test_local_run_prints_the_full_card():
    out = nfl_picks.summary(CARD, public=False)
    assert "Test Runner" in out and "78.6" in out


def test_the_default_follows_github_actions(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert "Test Runner" not in nfl_picks.summary(CARD)
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert "Test Runner" in nfl_picks.summary(CARD)


def test_the_baseball_sheet_is_not_printed_by_the_workflow():
    y = (ROOT / ".github" / "workflows" / "today.yml").read_text()
    for mode in ("today", "tomorrow"):
        assert f"python bots/mlb_dashboard.py --{mode} >" in y, f"--{mode} prints the sealed sheet into a public log"


def test_football_builds_on_saturday_and_before_a_standard_time_kickoff():
    y = (ROOT / ".github" / "workflows" / "nfl.yml").read_text()
    assert '"3 23 * * 6"' in y            # a Saturday refresh every week
    assert '"40 16 * 11,12,1,2 0"' in y   # inactives before the 18:00 UTC kickoff in standard time
