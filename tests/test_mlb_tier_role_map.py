"""THE WHOLE-BOARD TIER PICK MAP (bots/mlb_dashboard.py build_team_lane_role_map, off unless MLB_TIER_PICKS=on) on TEST hitters (2026-12-19).

One pick a CLUB a lane, a doubleheader is two games, a club with nobody has nobody, the switch off leaves the old map and the version label as they were,
the pick lock freezes the new roles (and their tier fields) at first pitch and never rewrites a locked row, and bots/pick_lock.py reads the new role words.
Every name and number is TEST data.
"""
import dataclasses
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bots"))
import bots.mlb_dashboard as md  # noqa: E402
import model_registry as reg  # noqa: E402
import pick_lock as pl  # noqa: E402

FUTURE = "2099-01-01T23:00:00Z"


def mk(**over) -> md.HitterRecord:
    kw = {}
    for f in dataclasses.fields(md.HitterRecord):
        if f.default is not dataclasses.MISSING:
            kw[f.name] = f.default
        elif f.default_factory is not dataclasses.MISSING:  # type: ignore[attr-defined]
            kw[f.name] = f.default_factory()  # type: ignore[misc]
        else:
            kw[f.name] = 0
    kw.update(over)
    return md.HitterRecord(**kw)


# the inputs of a man who is tier 1 in every lane; each test bends a few
ALL = dict(spot=2, o_hr=0.06, bl_hh=0.5, b_avg=0.27, b_k=0.18, p_k=0.2, p_h=0.22, p_gb=0.4, opp_rapg=4.6, park_pre=2.5, m_hr=0.5, mix_real=True)


def man(pid, team, game=9, **over):
    return mk(player_id=pid, name=f"Test {pid}", team=team, game_pk=game, game_time=FUTURE, lineup_spot=over.get("spot", 2), season_pa=500), dict(ALL, **over)


def world(*men):
    rows = [m[0] for m in men]
    inputs = {(m[0].game_pk, m[0].player_id): m[1] for m in men}
    md._MLB_INJ_OVERRIDE = []
    return rows, inputs


def run(*men):
    rows, inputs = world(*men)
    try:
        return md.build_team_lane_role_map(rows, inputs)
    finally:
        md._MLB_INJ_OVERRIDE = None


def test_one_pick_a_club_a_lane_and_top_on_the_better_hr_pick_of_the_game():
    roles, fields = run(
        man(1, "AAA", o_hr=0.08, b_avg=0.30, bl_hh=0.48),        # AAA's HR pick (higher power), HIT pick
        man(2, "AAA", o_hr=0.06, b_avg=0.26, bl_hh=0.55),        # AAA's TB pick (hard-hit), second in the rest
        man(3, "BBB", o_hr=0.07, b_avg=0.29, bl_hh=0.50),        # BBB's whole row
        man(4, "BBB", o_hr=0.06, b_avg=0.27, bl_hh=0.47, spot=6),   # spot 6: in no tier
    )
    # HR: AAA 1 (o_hr .08) and BBB 3 (.07); TOP is the better of the two = 1. HIT: AAA 1 (.30), BBB 3. HRR: lowest spot then avg: all spot 2 -> avg: 1, 3.
    # TB: hard-hit .46+ and spot <= 4: AAA man 2 (.55 over .48), BBB man 3 (.50)
    assert roles == {(9, 1): "TOP/HR/HIT/HRR", (9, 2): "CONTACT", (9, 3): "HR/HIT/HRR/CONTACT"}
    assert fields[(9, 1)] == {"tier_hr": 1, "tier_hit": 1, "tier_hrr": 1, "tier_tb": 1, "pick_rule": "mlb-tier-picks-v1"}
    assert fields[(9, 4)] == {"tier_hr": None, "tier_hit": None, "tier_hrr": None, "tier_tb": None, "pick_rule": "mlb-tier-picks-v1"}, "every read hitter carries his tiers, picked or not"


def test_a_tier_one_man_beats_a_tier_two_man_and_a_club_with_nobody_has_nobody():
    roles, fields = run(
        man(1, "AAA", o_hr=0.12, park_pre=2.0),                  # fails only the park: HR tier 2, with the better power
        man(2, "AAA", o_hr=0.056),                               # HR tier 1
        man(5, "CCC", spot=8),                                   # CCC has nobody in any lane
    )
    roles = {k: v for k, v in roles.items()}
    assert "HR" in roles[(9, 2)].split("/") and "HR" not in roles.get((9, 1), "").split("/")
    assert all(k[1] != 5 for k in roles), "a club whose men are in no tier has no pick, and no man is forced"
    assert fields[(9, 1)]["tier_hr"] == 2 and fields[(9, 2)]["tier_hr"] == 1


def test_a_doubleheader_is_two_games_and_a_club_has_a_pick_in_each():
    roles, _ = run(man(1, "AAA", game=11), man(2, "AAA", game=12))
    assert roles[(11, 1)].split("/")[0] == "TOP" and roles[(12, 2)].split("/")[0] == "TOP"
    assert set(roles[(11, 1)].split("/")) == {"TOP", "HR", "HIT", "HRR", "CONTACT"} == set(roles[(12, 2)].split("/"))


def test_a_man_with_no_inputs_is_never_a_pick_and_a_ruled_out_man_gives_the_lane_to_the_next():
    rows = [mk(player_id=1, name="Out Man", team="AAA", game_pk=9, game_time=FUTURE, lineup_spot=2), mk(player_id=2, name="Next Man", team="AAA", game_pk=9, game_time=FUTURE, lineup_spot=3)]
    inputs = {(9, 1): dict(ALL, o_hr=0.09), (9, 2): dict(ALL, spot=3)}
    from injury_status import key
    md._MLB_INJ_OVERRIDE = [{"name": "Out Man", "key": key("Out Man"), "team": "AAA", "status": "Out"}]
    try:
        roles, fields = md.build_team_lane_role_map(rows, inputs)
        assert all(k[1] == 2 for k in roles), "the man ruled out is no pick; the next man takes the club's lanes"
        assert fields[(9, 1)]["tier_hr"] == 1, "his tiers are still read and stamped"
        roles2, _ = md.build_team_lane_role_map(rows, {(9, 2): inputs[(9, 2)]})
        assert set(roles2) == {(9, 2)}
    finally:
        md._MLB_INJ_OVERRIDE = None


def test_the_switch_is_off_by_default_and_the_label_and_registry_are_the_old_ones():
    os.environ.pop("MLB_TIER_PICKS", None)
    assert md.mlb_tier_picks_on() is False
    assert reg.MODEL_VERSIONS["picks"] == "mlb_pickmap_v4" and reg.model_versions_snapshot()["picks"] == "mlb_pickmap_v4"
    os.environ["MLB_TIER_PICKS"] = "on"
    try:
        assert md.mlb_tier_picks_on() is True and reg.model_versions_snapshot()["picks"] == "mlb_pickmap_v5_tiers"
        assert reg.MODEL_VERSIONS["picks"] == "mlb_pickmap_v4", "the registry's own entry never changes: the snapshot carries the switch"
    finally:
        os.environ.pop("MLB_TIER_PICKS", None)


def test_with_the_switch_off_the_old_map_is_exactly_the_old_map():
    rows = [mk(player_id=i, name=f"Test {i}", team="AAA", game_pk=9, game_time=FUTURE, season_iso=0.30 - i * 0.02, hr_score=90.0 - i, board_score=90.0 - i, season_pa=500) for i in range(1, 7)]
    md._MLB_INJ_OVERRIDE = []
    try:
        a = md.build_game_pick_role_map(rows)
    finally:
        md._MLB_INJ_OVERRIDE = None
    assert a and all(set(v.split("/")) <= {"TOP", "HR", "HIT", "HRR", "CONTACT", "WATCH"} for v in a.values())
    # the old map does not read the tier switch or any tier input
    import inspect
    assert "MLB_TIER" not in inspect.getsource(md.build_game_pick_role_map) and "mlb_tiers" not in inspect.getsource(md.build_game_pick_role_map)


def test_the_lock_freezes_the_new_roles_and_their_tiers_and_never_rewrites_a_locked_game():
    roles1, fields1 = run(man(1, "AAA", o_hr=0.08), man(2, "AAA", o_hr=0.07))
    lock = {}
    started = {9: False}
    out_roles, out_fields = md.freeze_roles_at_first_pitch(roles1, fields1, lock, lambda pk: started[pk], True)
    assert out_roles == roles1 and out_fields == fields1
    assert lock["9"] == {str(pid): role for (pk, pid), role in roles1.items()} and lock["tier:9"]["1"]["tier_hr"] == 1
    # before first pitch a different run may re-pick (a lineup posted): the latest one stands
    roles2, fields2 = run(man(2, "AAA", o_hr=0.09), man(1, "AAA", o_hr=0.01))
    r2, f2 = md.freeze_roles_at_first_pitch(roles2, fields2, lock, lambda pk: started[pk], True)
    assert r2 == roles2 and roles2 != roles1 and lock["9"] == {str(pid): role for (pk, pid), role in roles2.items()}
    # first pitch: the lock wins, whatever the new run says, in the roles AND the tier fields
    started[9] = True
    roles3, fields3 = run(man(1, "AAA", o_hr=0.20), man(2, "AAA", o_hr=0.0))
    r3, f3 = md.freeze_roles_at_first_pitch(roles3, fields3, lock, lambda pk: started[pk], True)
    assert roles3 != roles2
    assert r3 == roles2 and f3 == fields2, "the pick made before first pitch stands, in either direction"
    assert lock["9"] == {str(pid): role for (pk, pid), role in roles2.items()}, "the stored lock is never rewritten after first pitch"


def test_the_lock_with_the_switch_off_is_the_old_lock():
    roles, _ = run(man(1, "AAA"))
    lock = {}
    r, f = md.freeze_roles_at_first_pitch(roles, {}, lock, lambda pk: False, False)
    assert r == roles and f == {} and list(lock) == ["9"], "no tier key is written when the tiers are off"
    # a game with no lock yet that has started takes this run's map (the old rule) and writes no lock
    lock2 = {}
    r2, _ = md.freeze_roles_at_first_pitch(roles, {}, lock2, lambda pk: True, False)
    assert r2 == roles and lock2 == {}


def test_a_non_digit_tier_key_in_the_lock_is_never_read_as_a_game():
    lock = {"tier:9": {"1": {"tier_hr": 1}}}
    r, f = md.freeze_roles_at_first_pitch({}, {}, lock, lambda pk: True, True)
    assert r == {} and f == {}


def test_pick_lock_reads_the_new_role_words():
    rows = [{"game_pk": 9, "player_id": 1, "name": "Test 1", "game_pick_role": "TOP/HR/HIT"}, {"game_pk": 9, "player_id": 2, "name": "Test 2", "game_pick_role": "CONTACT"},
            {"game_pk": 9, "player_id": 3, "name": "Test 3", "game_pick_role": ""}]
    got = pl.current_designations(rows)
    assert got["9"]["TOP"]["pid"] == 1 and got["9"]["HR"]["pid"] == 1 and got["9"]["HIT"]["pid"] == 1 and got["9"]["CONTACT"]["pid"] == 2
    assert set(got["9"]) == {"TOP", "HR", "HIT", "CONTACT"}
    # and the roles the tier map makes are all words pick_lock knows
    roles, _ = run(man(1, "AAA"), man(2, "BBB"))
    words = {w for v in roles.values() for w in v.split("/")}
    assert words <= set(pl.CATEGORIES)


def test_hitter_from_record_places_a_row_in_its_game_or_gives_nothing():
    import mlb_tier_inputs as ti
    game = {"venue": "900", "home": "1", "away": "2", "home_abbr": "AAA", "away_abbr": "BBB", "home_sp": "51", "away_sp": "50"}
    h = ti.hitter_from_record(mk(player_id=7, team="AAA", opponent="BBB", pitcher_id=50, lineup_spot=3, bats="L", pitcher_throws="R"), game)
    assert h == {"pid": "7", "team": "1", "opp": "2", "spot": 3, "spid": "50", "venue": "900", "bats": "L", "p_throws": "R"}
    h2 = ti.hitter_from_record(mk(player_id=7, team="BBB", pitcher_id=0, lineup_spot=0), game)
    assert h2["spid"] == "51" and h2["spot"] is None and h2["opp"] == "1", "no board starter: the schedule's probable; no spot: unknown"
    assert ti.hitter_from_record(mk(player_id=7, team="ZZZ"), game) is None and ti.hitter_from_record(mk(player_id=7, team="AAA"), None) is None
