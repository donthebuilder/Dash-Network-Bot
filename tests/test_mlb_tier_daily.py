"""THE DAILY RUN OF THE BASEBALL TIER STATE (bots/mlb_tier_daily.py + .github/workflows/mlb-tier-state.yml + the slate job's fetch step), 2026-12-19.

The decision (seed / advance / skip) and the read-back proof run on the same TEST season tests/test_mlb_tier_inputs.py builds by hand (every name and id is TEST
data). The workflow files are read as text and held to the wiring the bot needs: the state lands where mlb_dashboard.py looks for it, a failed run publishes
nothing, the slate job refuses a stale state, and nothing reads the state unless MLB_TIER_PICKS is on.
"""
import os
import re
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots"))
sys.path.insert(0, str(ROOT / "tests"))
import mlb_tier_daily as daily  # noqa: E402
import mlb_tier_inputs as ti  # noqa: E402
import test_mlb_tier_inputs as world  # noqa: E402

QUIET = lambda *_: None  # noqa: E731


def make_world(d, with_day1=True):
    bbe = os.path.join(d, "bbe")
    os.makedirs(bbe)
    world.write_bbe(bbe, "2025-04-01", world.rows_2025())
    r26 = world.rows_2026()
    world.write_bbe(bbe, "2026-04-01", [r for r in r26 if r["game_pk"] in (1, 999)])
    world.write_bbe(bbe, "2026-04-02", [r for r in r26 if r["game_pk"] == 2])
    if with_day1:
        world.write_bbe(bbe, "2027-04-01", world.rows_day1())
    f = ti.Fetcher(os.path.join(d, "cache"), sleep=0, get=world.fake_get_factory())
    return bbe, f


def test_no_state_is_seeded_through_the_day_and_proved():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d)
        root = os.path.join(d, "tiers")
        assert daily.decide(daily.state_file(root, 2027), "2027-04-01") == "seed"
        assert daily.run("2027-04-01", root, bbe, f, log=QUIET, seed_first_year=2025) == "seed"
        got = daily.check(daily.state_file(root, 2027), "2027-04-01")
        assert got["through"] == "2027-04-01" and got["season"] == 2027 and got["batters"] >= 1 and got["pitchers"] >= 1


def test_a_state_behind_is_advanced_one_day_and_a_second_slot_is_a_no_op():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d, with_day1=False)
        root = os.path.join(d, "tiers")
        daily.run("2027-03-31", root, bbe, f, log=QUIET, seed_first_year=2025)
        path = daily.state_file(root, 2027)
        assert ti.read_state(path)["through"] == "2027-03-31"
        world.write_bbe(bbe, "2027-04-01", world.rows_day1())
        assert daily.decide(path, "2027-04-01") == "advance"
        assert daily.run("2027-04-01", root, bbe, f, log=QUIET) == "advance"
        assert ti.read_state(path)["through"] == "2027-04-01"
        before = Path(path).read_bytes()
        assert daily.decide(path, "2027-04-01") == "skip"
        assert daily.run("2027-04-01", root, bbe, f, log=QUIET) == "skip"
        assert Path(path).read_bytes() == before, "the second slot of a morning must not touch the file"


def test_the_inputs_after_an_advance_equal_the_direct_build():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d, with_day1=False)
        root = os.path.join(d, "tiers")
        daily.run("2027-03-31", root, bbe, f, log=QUIET, seed_first_year=2025)
        world.write_bbe(bbe, "2027-04-01", world.rows_day1())
        daily.run("2027-04-01", root, bbe, f, log=QUIET)
        st = ti.read_state(daily.state_file(root, 2027))
        want = world.build_direct()
        assert ti.hitter_inputs_on(st, "2027-04-02", world.A) == ti.hitter_inputs_on(want, "2027-04-02", world.A)


def test_a_forced_advance_with_no_state_is_refused_and_writes_nothing():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d)
        root = os.path.join(d, "tiers")
        try:
            daily.run("2027-04-01", root, bbe, f, mode="advance", log=QUIET)
        except FileNotFoundError as e:
            assert "mode seed" in str(e)
        else:
            raise AssertionError("an advance with no state must be refused")
        assert not os.path.exists(daily.state_file(root, 2027))


def test_a_day_with_a_game_still_live_fails_and_leaves_the_file_as_it_was():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d, with_day1=False)
        root = os.path.join(d, "tiers")
        daily.run("2027-03-31", root, bbe, f, log=QUIET, seed_first_year=2025)
        path = daily.state_file(root, 2027)
        before = Path(path).read_bytes()
        base = world.fake_get_factory()

        def live(url):
            j = base(url)
            if "/schedule" in url and "startDate=2027-04" in url:
                for dd in j["dates"]:
                    for g in dd["games"]:
                        g["status"] = {"abstractGameState": "Live", "detailedState": "In Progress"}
            return j
        f2 = ti.Fetcher(os.path.join(d, "cache2"), sleep=0, get=live)
        try:
            daily.run("2027-04-01", root, bbe, f2, log=QUIET)
        except ValueError as e:
            assert "not final" in str(e)
        else:
            raise AssertionError("a day that is not over must not be added")
        assert Path(path).read_bytes() == before


def test_check_refuses_a_state_that_is_not_through_the_day_or_has_no_prior():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d)
        root = os.path.join(d, "tiers")
        daily.run("2027-04-01", root, bbe, f, log=QUIET, seed_first_year=2025)
        path = daily.state_file(root, 2027)
        try:
            daily.check(path, "2027-04-02")
        except ValueError as e:
            assert "through" in str(e)
        else:
            raise AssertionError("a state through 04-01 is not through 04-02")
        st = ti.read_state(path)
        st["prior"]["ready"] = False
        ti.write_state(st, path)
        try:
            daily.check(path, "2027-04-01")
        except ValueError as e:
            assert "priors" in str(e)
        else:
            raise AssertionError("a state with no frozen priors must not pass")


def test_the_slate_check_wants_the_state_through_the_day_before():
    with tempfile.TemporaryDirectory() as d:
        bbe, f = make_world(d)
        root = os.path.join(d, "tiers")
        daily.run("2027-04-01", root, bbe, f, log=QUIET, seed_first_year=2025)
        path = daily.state_file(root, 2027)
        daily.fresh_for(path, "2027-04-02")                      # through 04-01: fresh for the 04-02 slate
        for bad in ("2027-04-03", "2027-04-01"):                 # a day short, and a state that already holds the slate's own day
            try:
                daily.fresh_for(path, bad)
            except ValueError:
                continue
            raise AssertionError(f"fresh_for must refuse a {bad} slate")
        assert daily.main(["--fresh-for", "2027-04-02", "--root", root]) == 0
        assert daily.main(["--fresh-for", "2027-04-05", "--root", root]) == 1


# ── the workflow files (read as text: the CI image has no YAML parser) ──

def text_of(rel):
    return (ROOT / rel).read_text()


def step_block(text, name_start):
    """The text of one step: from its `- name: <name_start...>` line to the next `- name:` / `- uses:` at the same indent."""
    m = re.search(r"^( +)- (?:name|uses): " + re.escape(name_start) + r".*?(?=^\1- (?:name|uses):|\Z)", text, re.M | re.S)
    assert m, name_start
    return m.group(0)


def test_the_state_workflow_is_wired_the_way_the_bot_reads_it():
    text = text_of(".github/workflows/mlb-tier-state.yml")
    assert re.search(r"^on:\n  workflow_dispatch:", text, re.M)
    assert not re.search(r"^  schedule:", text, re.M), "off for the offseason: the schedule block is commented until spring"
    assert re.search(r"^  # schedule:\n\s*#- cron: '41 10 \* \* \*'", text, re.M), "the commented slots must stay written down"
    assert "mlb_season_guard.py" in text and "needs: [guard]" in text
    assert "mlb_tier_daily.py" in text and "backfill_bbe_history.py harvest" in text
    pub = step_block(text, "3 · publish the state")
    assert "steps.run.outputs.changed == 'true'" in pub
    assert "git add --sparse" in pub and "HEAD:bbe-history" in pub and "exit 1" in pub
    assert "git add -A" not in text and "git add ." not in text
    assert "public/data/current/mlb_tiers" in text
    dash = text_of("bots/mlb_dashboard.py")
    assert 'os.path.join("public", "data", "current", "mlb_tiers", f"state_{str(day)[:4]}.json.gz")' in dash
    assert "state_${{ steps.d.outputs.year }}.json.gz" in text
    assert re.search(r"concurrency:\n  group: mlb-tier-state\n  cancel-in-progress: false", text)


def test_the_slate_job_fetches_only_when_on_and_refuses_a_stale_state():
    text = text_of(".github/workflows/today.yml")
    fetch = step_block(text, "Fetch the baseball tier state")
    assert "if: ${{ vars.MLB_TIER_PICKS == 'on' }}" in fetch and "continue-on-error: true" in fetch
    assert "--fresh-for" in fetch and "rm -f" in fetch and "ref=bbe-history" in fetch
    run = step_block(text, "Run scoring bot (today)")
    assert "MLB_TIER_PICKS: ${{ vars.MLB_TIER_PICKS }}" in run
    assert text.index("Fetch the baseball tier state") < text.index("name: Run scoring bot (today)")


def test_the_seed_job_reads_every_batted_ball_and_a_normal_morning_reads_two_weeks():
    text = text_of(".github/workflows/mlb-tier-state.yml")
    assert "bbe_*.jsonl" in text and "seq 0 14" in text, "cold start = every file since 2024; a normal morning = the last 15 days"
    assert daily.SEED_FIRST_YEAR == 2024
