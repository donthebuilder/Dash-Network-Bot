"""THE HARNESS MAP STAYS TRUE (2026-12-22). scripts/harness_map.json places every test in one area and names every workflow; docs/HARNESS.md is
generated from it. A test or workflow that is not placed, a file of record that is gone, a shared table without a pinned hash, or a page that is out of
date fails here. Reads only this repo.

Run: python3 tests/test_harness_map.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import harness  # noqa: E402


def test_every_test_and_workflow_is_placed():
    bad = harness.problems(harness.load())
    assert not bad, "\n".join(bad)


def test_the_page_is_current():
    m = harness.load()
    with open(harness.DOC, encoding="utf-8") as f:
        assert f.read() == harness.build(m), "docs/HARNESS.md is out of date: python3 scripts/harness.py --write"


def test_a_workflow_state_is_read_from_its_file():
    assert harness.workflow_state("tests.yml") == "ci"
    assert harness.workflow_state("nfl.yml") == "live"
    states = {harness.workflow_state(w) for w in harness.workflow_files()}
    assert states <= {"live", "off", "manual", "ci"}


if __name__ == "__main__":
    test_every_test_and_workflow_is_placed()
    test_the_page_is_current()
    test_a_workflow_state_is_read_from_its_file()
    print("harness map: 3 checks passed")
