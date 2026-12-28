"""nfl_fantasy_stats.parse_game against a REAL Week 1 summary (TB@CIN,
2026-09-13, ESPN event 401872925, trimmed to the keys the parser reads).

Run: python3 tests/test_nfl_fantasy_stats.py
"""
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bots" / "nfl"))
import nfl_fantasy_stats as fs  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "espn_summary_401872925_tb_cin_2026w1.json"


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def main():
    summary = json.loads(FIX.read_text())
    players, defense, notes = fs.parse_game(summary, "CIN", "TB", 33, 27)
    by_name = {v["_name"]: v for v in players.values()}

    # Baker Mayfield: 23/28 216 0 TD 0 INT, 3 fumbles lost, 9-yd rushing TD.
    bm = by_name["Baker Mayfield"]
    check(bm["passing_yards"] == 216 and bm["passing_touchdowns"] == 0 and bm["interceptions"] == 0, bm)
    check(bm["fumbles_lost"] == 3, bm)
    check(bm["rushing_touchdowns"] == 1, bm)

    # Bucky Irving: 8-45-1 rushing.
    bi = by_name["Bucky Irving"]
    check(bi["rushing_yards"] == 45 and bi["rushing_touchdowns"] == 1, bi)

    # Emeka Egbuka: 5-63-0 receiving.
    ee = by_name["Emeka Egbuka"]
    check(ee["receptions"] == 5 and ee["receiving_yards"] == 63, ee)

    # Kickers, placed by distance off scoringPlays: McLaughlin 34 + 51,
    # McPherson 20, 55, 58, 32. XP from the box (3/3, 3/3).
    cm = by_name["Chase McLaughlin"]
    check((cm["field_goals_0_39"], cm["field_goals_40_49"], cm["field_goals_50_plus"]) == (1, 0, 1), cm)
    check(cm["extra_points"] == 3, cm)
    em = by_name["Evan McPherson"]
    check((em["field_goals_0_39"], em["field_goals_40_49"], em["field_goals_50_plus"]) == (2, 0, 2), em)
    check(not [n for n in notes if "FG" in n], notes)

    # D/ST. TB's INT-return TD (Trotter) is a defensive TD for TB; CIN's
    # fumble-return TD (Knight) is one for CIN. Fumble recoveries are the
    # opponent's fumbles lost: TB lost 4 -> CIN recovered 4.
    check(defense["TB"]["points_allowed"] == 33 and defense["CIN"]["points_allowed"] == 27, defense)
    check(defense["TB"]["def_touchdowns"] == 1 and defense["CIN"]["def_touchdowns"] == 1, defense)
    check(defense["CIN"]["def_fumble_recoveries"] == 4, defense)
    check(defense["TB"]["def_interceptions"] >= 1, defense)

    # Every emitted key is one the site's fantasy_points_for_stats reads.
    for row in players.values():
        for k in fs.PLAYER_KEYS:
            check(isinstance(row[k], float), (k, row))

    # A scheduled game contributes nothing (build() skips it; parse_game on
    # an empty summary must not invent a line either).
    p2, d2, _ = fs.parse_game({}, "A", "B", 0, 0)
    check(p2 == {}, p2)
    check(d2["A"]["def_sacks"] == 0 and d2["A"]["points_allowed"] == 0, d2)

    print(f"ok  {len(players)} lines parsed, {len(notes)} note(s)")


def test_week_file():
    """THE WEEK FILE only gains (TEST data: made-up ids and lines)."""
    def g(gid, done):
        return {"game_id": gid, "week": 8, "home": "AAA", "away": "BBB", "home_score": 1, "away_score": 2,
                "state": "post" if done else "pre", "completed": done}
    base = {"season": 2026, "week": 8, "built_at": "t1", "source": "espn"}
    # Sunday: the Sunday game is final, Monday's has not started; the slate still lists the Monday clubs
    sunday = {**base, "games": [g("1", True), g("2", False)], "players": {"p-sun": {"receptions": 3}},
              "defense": {"AAA": {"def_sacks": 1}}, "player_game": {"p-sun": "1"}, "xw": {"e-sun": "p-sun", "e-mon": "p-mon"}}
    one = fs.merge_week(None, sunday)
    check(one["closed"] is False and one["counts"]["final_games"] == 1, one["counts"])
    # a later run: Monday's game is final, but this run's slate has moved on and no longer joins the Sunday man
    later = {**base, "built_at": "t2", "games": [g("1", True), g("2", True)], "players": {"p-mon": {"receptions": 7}},
             "defense": {"CCC": {"def_sacks": 2}}, "player_game": {"p-mon": "2"}, "xw": {"e-mon": "p-mon"}}
    two = fs.merge_week(one, later)
    check(two["closed"] is True, "every game final closes the week")
    check(two["players"] == {"p-sun": {"receptions": 3}, "p-mon": {"receptions": 7}}, "a line already joined is never lost")
    check(two["player_game"] == {"p-sun": "1", "p-mon": "2"} and two["xw"]["e-sun"] == "p-sun", "its game and its id stay too")
    check(set(two["defense"]) == {"AAA", "CCC"}, two["defense"])
    # a final game is never taken back; a copy of another week is ignored
    back = fs.merge_week(two, {**base, "built_at": "t3", "games": [g("1", True), g("2", False)], "players": {}, "defense": {}})
    check(back["closed"] is True, "a game the file has as final stays final")
    other = fs.merge_week({**two, "week": 7}, sunday)
    check(other["players"] == {"p-sun": {"receptions": 3}} and other["closed"] is False, "another week's copy is not merged in")
    check(fs.WEEK_FILE.format(season=2026, week=9) == "nfl_fantasy_stats_2026_w09.json", "the name the site asks for")
    print("ok  week file: only gains, closes when every game is final")


# ---------------------------------------------------------------------------
# TEST data below: made-up players, ids and plays, written in ESPN's real
# shapes (scoringPlays text as ESPN writes it in 2026; a play's `team.id` is
# the side that scored, `drives[].plays[].start.team.id` the side that had the
# ball at the snap). Team "HOM" is id "1", "AWY" is id "2".
# ---------------------------------------------------------------------------
_TEAM_IDS = {"HOM": "1", "AWY": "2"}


def _cat(name, keys, rows):
    return {"name": name, "keys": keys,
            "athletes": [{"athlete": {"id": eid, "displayName": nm}, "stats": st} for eid, nm, st in rows]}


def _test_summary(scoring, drive_plays=()):
    """A minimal TEST summary: HOM has a QB, a RB, a WR and a TE; AWY a QB and a WR."""
    box = [
        {"team": {"abbreviation": "HOM"}, "statistics": [
            _cat("passing", ["passingYards", "passingTouchdowns", "interceptions"], [("t-qb1", "Test Passer", ["200", "1", "0"])]),
            _cat("rushing", ["rushingYards", "rushingTouchdowns"], [("t-rb1", "Test Runner", ["50", "1"])]),
            _cat("receiving", ["receptions", "receivingYards", "receivingTouchdowns"],
                 [("t-wr1", "Test Receiver", ["5", "60", "1"]), ("t-te1", "Test Tightend", ["1", "4", "0"])]),
        ]},
        {"team": {"abbreviation": "AWY"}, "statistics": [
            _cat("passing", ["passingYards", "passingTouchdowns", "interceptions"], [("t-qb2", "Test Awayqb", ["180", "0", "1"])]),
            _cat("receiving", ["receptions", "receivingYards", "receivingTouchdowns"], [("t-wr2", "Test Awaywr", ["4", "40", "0"])]),
        ]},
    ]
    return {"boxscore": {"players": box}, "scoringPlays": list(scoring),
            "drives": {"previous": [{"plays": list(drive_plays)}]}}


def _sp(pid, team, text):
    return {"id": pid, "team": {"id": _TEAM_IDS[team], "abbreviation": team},
            "scoringType": {"displayName": "Touchdown"}, "text": text}


def _snap(pid, team_with_ball, down):
    return {"id": pid, "start": {"down": down, "team": {"id": _TEAM_IDS[team_with_ball]}}}


def test_two_point_pass_credits_passer_and_receiver():
    """TEST data. A successful 2-pt pass is +1 for the passer AND +1 for the receiver."""
    s = _test_summary([_sp("p1", "HOM", "Test Receiver 12 Yd pass from Test Passer "
                                        "(Test Passer Pass to Test Tightend for Two-Point Conversion)")])
    players, _, notes = fs.parse_game(s, "HOM", "AWY", 8, 0)
    check(players["t-qb1"]["two_point_conversions"] == 1, ("passer", players["t-qb1"]))
    check(players["t-te1"]["two_point_conversions"] == 1, ("receiver", players["t-te1"]))
    check(players["t-wr1"]["two_point_conversions"] == 0, "the TD scorer did not convert")
    check(not [n for n in notes if "2-pt" in n], notes)
    # the older "Receiver Pass From Passer" wording credits the same two men
    s = _test_summary([_sp("p1", "HOM", "Test Runner 1 Yd Rush "
                                        "(Test Tightend Pass From Test Passer for Two-Point Conversion)")])
    players, _, _ = fs.parse_game(s, "HOM", "AWY", 8, 0)
    check(players["t-qb1"]["two_point_conversions"] == 1 and players["t-te1"]["two_point_conversions"] == 1, players)
    print("ok  2-pt pass: passer +1 and receiver +1")


def test_two_point_run_credits_runner_only():
    """TEST data. A successful 2-pt run is +1 for the runner and nobody else; a failed try credits no one."""
    s = _test_summary([
        _sp("p1", "HOM", "Test Receiver 9 Yd pass from Test Passer (Test Runner Run for Two-Point Conversion)"),
        _sp("p2", "HOM", "Test Receiver 3 Yd pass from Test Passer (Two-Point Pass Conversion Failed)"),
        _sp("p3", "HOM", "Test Runner 2 Yd Rush (Two-Point Run Conversion Failed)"),
    ])
    players, _, _ = fs.parse_game(s, "HOM", "AWY", 20, 0)
    got = {e: r["two_point_conversions"] for e, r in players.items() if r["two_point_conversions"]}
    check(got == {"t-rb1": 1.0}, got)
    print("ok  2-pt run: runner +1 only; failed tries credit no one")


def test_offense_recovering_own_fumble_is_not_a_dst_td():
    """TEST data. HOM has the ball (2nd & goal), fumbles, and HOM's tight end falls on it in the end zone:
    no D/ST touchdown for HOM (or anyone)."""
    s = _test_summary([_sp("p9", "HOM", "Test Tightend 0 Yd Fumble Recovery (Test Kicker Kick)")],
                      [_snap("p9", "HOM", 2)])
    _, defense, notes = fs.parse_game(s, "HOM", "AWY", 7, 0)
    check(defense["HOM"]["def_touchdowns"] == 0 and defense["AWY"]["def_touchdowns"] == 0, defense)
    check([n for n in notes if "offense recovered its own fumble" in n], notes)
    print("ok  offense recovers its own fumble for a TD: no D/ST TD")


def test_defense_recovering_fumble_is_a_dst_td():
    """TEST data. AWY has the ball, fumbles, and HOM's defense recovers for the TD: a HOM D/ST touchdown.
    Same words as the offensive case -- only the team ids differ."""
    s = _test_summary([_sp("p9", "HOM", "Test Rusher Fumble Recovery in End Zone (Test Kicker Kick)"),
                       _sp("p10", "AWY", "Test Lbacker 40 Yd Fumble Return (Test Kicker Kick)")],
                      [_snap("p9", "AWY", 1), _snap("p10", "HOM", 3)])
    _, defense, notes = fs.parse_game(s, "HOM", "AWY", 7, 7)
    check(defense["HOM"]["def_touchdowns"] == 1 and defense["AWY"]["def_touchdowns"] == 1, defense)
    check(not [n for n in notes if "fumble" in n.lower()], notes)
    # no possession data (play missing from drives) or a no-down/4th-down play (a kick): kept as D/ST, logged
    s = _test_summary([_sp("p11", "HOM", "Test Gunner 0 Yd Fumble Recovery (Test Kicker Kick)")],
                      [_snap("p11", "HOM", 4)])
    _, defense, notes = fs.parse_game(s, "HOM", "AWY", 7, 0)
    check(defense["HOM"]["def_touchdowns"] == 1 and [n for n in notes if "kept as D/ST" in n], (defense, notes))
    s = _test_summary([_sp("p12", "HOM", "Test Rusher 5 Yd Fumble Return (Test Kicker Kick)")])
    _, defense, notes = fs.parse_game(s, "HOM", "AWY", 7, 0)
    check(defense["HOM"]["def_touchdowns"] == 1 and [n for n in notes if "no possession data" in n], (defense, notes))
    print("ok  defense recovers a fumble for a TD: D/ST TD")


def _test_build(week, roster, slate_players, extra_xw=None):
    """build() on the TEST summary, with ESPN and the clock replaced by made-up values."""
    game = {"game_id": "t-g1", "week": week, "home": "HOM", "away": "AWY", "home_score": 20, "away_score": 10,
            "state": "post", "completed": True, "kickoff": "t"}

    class FrozenClock:
        timezone = fs.dt.timezone

        class datetime:
            @staticmethod
            def now(tz=None):
                return dt.datetime(2026, 1, 1, tzinfo=tz)

    keep = fs.nfl_espn.fetch, fs.fetch_summary, fs.dt
    fs.nfl_espn.fetch = lambda **kw: [dict(game)]
    fs.fetch_summary = lambda gid: _test_summary([])
    fs.dt = FrozenClock
    try:
        return fs.build({"season": 2026, "week": week, "players": slate_players}, 2026, week, extra_xw=extra_xw, roster_json=roster)
    finally:
        fs.nfl_espn.fetch, fs.fetch_summary, fs.dt = keep


# TEST data: the slate lists the passer (with his id) and the runner (with none); the roster has both, plus a receiver the
# slate never listed. The tight end and both AWY men are on neither.
_SLATE = [{"player_id": "g-qb1", "espn_id": "t-qb1"}, {"player_id": "g-rb1", "espn_id": None}]
_ROSTER = {"players": [{"gsis_id": "g-qb1", "espn_id": "t-qb1"}, {"gsis_id": "g-rb1", "espn_id": "t-rb1"},
                       {"gsis_id": "g-wr1", "espn_id": "t-wr1"}, {"gsis_id": "g-noid", "espn_id": None}]}


def test_roster_ids_fill_the_gaps():
    """TEST data. From the start week on, a man on the roster and not on the slate gets his own line."""
    season, week = fs.ROSTER_IDS_FROM
    check(season == 2026, "this test's made-up season is the start season")
    before = _test_build(week, None, _SLATE)
    check(set(before["players"]) == {"g-qb1"}, "with no roster file only the slate's ids join")
    now = _test_build(week, _ROSTER, _SLATE)
    check(set(now["players"]) == {"g-qb1", "g-rb1", "g-wr1"}, now["players"].keys())
    wr = now["players"]["g-wr1"]
    check((wr["receptions"], wr["receiving_yards"], wr["receiving_touchdowns"]) == (5, 60, 1), ("his own line", wr))
    check(now["players"]["g-rb1"]["rushing_yards"] == 50, "a slate man with no ESPN id is found by the roster")
    check(now["player_game"]["g-wr1"] == "t-g1", now["player_game"])
    check(now["players"]["g-qb1"] == before["players"]["g-qb1"], "a man already joined is unchanged")
    # on neither the slate nor the roster: dropped and counted, never matched by name
    check(now["counts"]["unjoined"] == 3, now["counts"])
    # only the roster ids that joined are kept; a later run of the week joins them even if the man has left the roster
    check(now["xw"] == {"t-qb1": "g-qb1", "t-rb1": "g-rb1", "t-wr1": "g-wr1"}, now["xw"])
    check(set(_test_build(week, None, _SLATE, now["xw"])["players"]) == set(now["players"]), "the kept ids join on their own")
    print("ok  roster ids: a man off the slate gets his line; a man on neither is dropped and counted")


def test_the_slates_id_wins():
    """TEST data. A roster that disagrees with the slate changes nothing for a man the slate has an id for."""
    _, week = fs.ROSTER_IDS_FROM
    wrong = {"players": [{"gsis_id": "g-other", "espn_id": "t-qb1"}, {"gsis_id": "g-qb1", "espn_id": "t-wr1"}]}
    check(_test_build(week, wrong, _SLATE) == _test_build(week, None, _SLATE), "the slate's pair stands")
    print("ok  the slate's own id wins over the roster's")


def test_an_earlier_week_is_unchanged():
    """TEST data. The week before the start comes out byte for byte the same with and without the roster."""
    _, week = fs.ROSTER_IDS_FROM
    a = json.dumps(_test_build(week - 1, None, _SLATE)).encode()
    b = json.dumps(_test_build(week - 1, _ROSTER, _SLATE)).encode()
    check(a == b, "an earlier week must not change")
    check(fs.ROSTER_IDS_FROM == (2026, 16), "the start week never moves back: published weeks would change")
    print("ok  an earlier week is byte for byte unchanged")


def test_a_playoff_week_reads_the_playoff_list():
    """TEST data. ESPN keeps the playoffs on their own list with its own week count: "regular season, week 19" holds no games."""
    real, asked = fs.nfl_espn.fetch, []
    lists = {(2, 18): [{"game_id": "t-18", "week": 18, "home": "AAA", "away": "BBB", "state": "pre"}],
             (3, 1): [{"game_id": "t-19", "week": 19, "home": "AAA", "away": "BBB", "state": "pre"}, {"game_id": "t-x", "home": "TBD", "away": "TBD", "state": "pre"}]}
    fs.nfl_espn.fetch = lambda seasontype, week, year: asked.append((seasontype, week)) or lists.get((seasontype, week), [])
    try:
        out = {w: fs.build({"season": 2026, "week": w, "players": []}, 2026, w) for w in (18, 19)}
    finally:
        fs.nfl_espn.fetch = real
    check(asked == [(2, 18), (3, 1)], asked)
    check([g["game_id"] for g in out[18]["games"]] == ["t-18"], out[18]["games"])
    check([(g["game_id"], g["week"]) for g in out[19]["games"]] == [("t-19", 19)], ("the wild card game, and none with no clubs", out[19]["games"]))
    check(out[19]["week"] == 19, out[19]["week"])
    print("ok  a playoff week reads ESPN's playoff list")


if __name__ == "__main__":
    test_a_playoff_week_reads_the_playoff_list()
    main()
    test_week_file()
    test_two_point_pass_credits_passer_and_receiver()
    test_two_point_run_credits_runner_only()
    test_offense_recovering_own_fumble_is_not_a_dst_td()
    test_defense_recovering_fumble_is_a_dst_td()
    test_roster_ids_fill_the_gaps()
    test_the_slates_id_wins()
    test_an_earlier_week_is_unchanged()
