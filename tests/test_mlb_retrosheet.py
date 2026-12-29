"""bots/mlb_retrosheet.py: Retrosheet's event codes read into plays, runs, outs and bases.

TEST DATA throughout: a made-up game between made-up men, written in Retrosheet's format. No network.

Run: PYTHONPATH=.:bots python3 -m pytest -q tests/test_mlb_retrosheet.py
"""
import gzip
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bots"))
import mlb_retrosheet as R  # noqa: E402

HANDS = {"testb001": ("B", "R"), "testr001": ("R", "R"), "testl001": ("L", "L"), "pitch001": ("R", "R"), "pitch002": ("L", "L"), "pitch003": ("R", "R")}


def did(event):
    e = R.read_event(event)
    return e["result"], e["moves"], e["outs"], len(e["rbi"])


@pytest.mark.parametrize("event, want", [
    ("S8/L8+.2-H;1-3", ("single", {0: 1, 2: 4, 1: 3}, set(), 1)),
    ("D7/L7L.1XH(752)", ("double", {0: 2}, {1}, 0)),
    ("DGR/F89XD.1-3", ("double", {0: 2, 1: 3}, set(), 0)),
    ("HR/F7LD.1-H", ("home_run", {0: 4, 1: 4}, set(), 2)),
    ("K", ("strikeout", {}, {0}, 0)),
    ("K+WP.B-1", ("strikeout", {0: 1}, set(), 0)),
    ("K+CS2(24)/DP", ("strikeout", {}, {0, 1}, 0)),
    ("W+WP.3-H(NR);2-3", ("walk", {0: 1, 3: 4, 2: 3}, set(), 0)),
    ("IW", ("walk", {0: 1}, set(), 0)),
    ("HP.1-2", ("hit_by_pitch", {0: 1, 1: 2}, set(), 0)),
    ("63/G6M", ("out_in_play", {}, {0}, 0)),
    ("9/SF/F9.3-H", ("out_in_play", {3: 4}, {0}, 1)),
    ("64(1)3/GDP/G6.3-H(NR)", ("out_in_play", {3: 4}, {1, 0}, 0)),
    ("54(1)/FO/G5", ("out_in_play", {0: 1}, {1}, 0)),
    ("8(B)84(2)/LDP/L8", ("out_in_play", {}, {0, 2}, 0)),
    ("E6/TH/G6.1-3", ("error", {0: 1, 1: 3}, set(), 0)),
    ("6E3/G6", ("error", {0: 1}, set(), 0)),
    ("FC5/G5.3XH(52)", ("fielders_choice", {0: 1}, {3}, 0)),
    ("C/E2.1-2", ("interference", {0: 1, 1: 2}, set(), 0)),
    ("SBH;SB2", (None, {3: 4, 1: 2}, set(), 0)),
    ("CS2(26)", (None, {}, {1}, 0)),
    ("CS2(2E4).1-3", (None, {1: 3}, set(), 0)),
    ("PO1(E1/TH).1-2", (None, {1: 2}, set(), 0)),
    ("POCS2(1361)", (None, {}, {1}, 0)),
    ("WP.3-H;1-2", (None, {3: 4, 1: 2}, set(), 0)),
    ("FLE5/P5F", (None, {}, set(), 0)),
    ("S7.2XH(7E2)", ("single", {0: 1, 2: 4}, set(), 1)),                 # the error cancels the out
    ("S7.BX2(7E4)(46)", ("single", {}, {0}, 0)),                         # a clean put-out after the error does not
])
def test_event_codes(event, want):
    assert did(event) == want


def test_where_the_ball_went():
    got = {e: (R.read_event(e)["ball_type"], R.read_event(e)["location"]) for e in ("HR/F78XD.1-H", "54(B)/BG25/SH.1-2", "63/G6M+", "S7", "K")}
    assert got == {"HR/F78XD.1-H": ("fly", "78XD"), "54(B)/BG25/SH.1-2": ("bunt_ground", "25"), "63/G6M+": ("ground", "6M"), "S7": (None, None), "K": (None, None)}


def test_a_code_nobody_knows_stops_the_load():
    with pytest.raises(ValueError):
        R.read_event("ZZ9")


GAME = """id,TST202604010
info,visteam,VIS
info,hometeam,TST
info,site,TST01
info,date,2026/04/01
info,number,0
info,gametype,regular
info,starttime,7:05PM
info,daynight,night
info,temp,0
info,winddir,unknown
info,windspeed,-1
info,sky,dome
info,precip,none
info,umphome,umpir901
info,umplf,(none)
info,attendance,0
start,testb001,"Test Both",0,1,8
start,testr001,"Test Right",0,2,6
start,testl001,"Test Left",0,3,10
start,pitch001,"Test Arm",0,0,1
start,pitch002,"Test Lefty",1,0,1
play,1,0,testb001,31,BBCBB,W
play,1,0,testr001,00,,NP
sub,runne001,"Test Runner",0,1,12
play,1,0,testr001,00,.,SB2
play,1,0,testr001,01,.CX,S7/L7
play,1,0,testl001,00,,NP
sub,pitch003,"Test Reliever",1,0,1
play,1,0,testl001,00,.X,64(1)3/GDP/G6.2-3
play,1,0,testb001,02,CSS,K
play,1,1,testr001,00,X,HR/F7
play,1,1,testr001,02,CCC,K
play,1,1,testr001,02,CCC,K
play,1,1,testr001,02,CCC,K
radj,testl001,2
play,2,0,testr001,00,X,S8.2-H
play,2,0,testb001,??,,5(1)/FO/G5
"""


def game(text=GAME):
    return R.read_game(next(R.games_in(text.splitlines())), HANDS, {"TST01": {"name": "Test Park", "city": "Testville"}})


def test_a_game_adds_up():
    g = game()
    assert g["faults"] == [] and (g["games"][0]["away_score"], g["games"][0]["home_score"]) == (1, 1)
    first, second, third = g["plate_appearances"][:3]
    assert (first["pitcher"], first["bat_hand"], first["pit_hand"], first["balls"], first["strikes"]) == ("pitch002", "R", "L", "3", "1")   # both hands
    assert (second["on1"], second["on2"], second["outs"]) == (None, "runne001", 0)        # the pinch runner, after his steal
    assert (third["pitcher"], third["on1"], third["on2"], third["outs_made"]) == ("pitch003", "testr001", "runne001", 2)
    steal = g["running_plays"][0]
    assert (steal["event"], steal["on1"], steal["before_pa"]) == ("SB2", "runne001", 2)


def test_the_extra_inning_runner_and_an_unknown_count():
    last = game()["plate_appearances"][-2:]
    assert (last[0]["on2"], last[0]["runs"], last[0]["rbi"], last[0]["fld_score"]) == ("testl001", 1, 1, 1)
    assert (last[1]["balls"], last[1]["strikes"], last[1]["bat_order"]) == (None, None, 1)


def test_unknown_facts_are_blank_and_never_zero():
    g = game()["games"][0]
    assert [g[k] for k in ("temp_f", "wind_dir", "wind_mph", "ump_lf", "attendance", "minutes")] == [None] * 6
    assert (g["park"], g["sky"], g["precip"], g["ump_home"], g["date"]) == ("Test Park", "dome", "none", "umpir901", "2026-04-01")


def test_a_force_with_the_bases_full_moves_everybody_up():
    text = GAME.split("play,1,0")[0] + "".join(f"play,1,0,{e}\n" for e in (
        "testb001,00,,W", "testr001,00,,W.1-2", "testl001,00,,W.2-3;1-2", "testb001,00,X,5(2)/FO/G5.3-H;B-1", "testr001,00,X,8/F8", "testl001,00,X,8/F8"))
    g = game(text)
    assert g["faults"] == []
    assert [g["plate_appearances"][4][b] for b in ("on1", "on2", "on3")] == ["testb001", "testl001", None]


def test_a_player_gets_an_mlb_id_only_on_one_sure_match():
    tables = {"plate_appearances": [], "running_plays": [], "games": [], "lineups": [{"player": p} for p in ("a", "b", "c")]}
    man = {"fullname": "", "bats": "R", "throws": "R"}
    bio = [{**man, "id": "a", "lastname": "Peña Jr.", "usename": "One", "birthdate": "20000101"}, {**man, "id": "b", "lastname": "Twin", "usename": "Two", "birthdate": "20000102"},
           {**man, "id": "c", "lastname": "Other", "usename": "Three", "birthdate": "20000103"}]
    mlb = [{"id": 1, "birthDate": "2000-01-01", "lastName": "Pena", "firstName": "One"}, {"id": 2, "birthDate": "2000-01-02", "lastName": "Twin", "firstName": "X"},
           {"id": 3, "birthDate": "2000-01-02", "lastName": "Twin", "firstName": "Y"}, {"id": 4, "birthDate": "2001-01-03", "lastName": "Other", "firstName": "Three"}]
    assert {p["retro_id"]: p["mlb_id"] for p in R.people(tables, bio, mlb)} == {"a": 1, "b": None, "c": None}


def test_the_files_carry_the_credit_and_are_the_same_bytes_twice(tmp_path):
    tables = {**game(), "people": []}
    R.write(tables, tmp_path / "a", 2026)
    R.write(tables, tmp_path / "b", 2026)
    for name in R.COLUMNS:
        a = (tmp_path / "a" / f"{name}.csv.gz").read_bytes()
        assert a == (tmp_path / "b" / f"{name}.csv.gz").read_bytes()
        assert gzip.decompress(a).decode().split("\n")[0] == ",".join(R.COLUMNS[name])
    assert "copyrighted by Retrosheet" in (tmp_path / "a" / "NOTICE.txt").read_text()


def test_the_job_is_by_hand_and_asks_nothing_robots_txt_closes():
    wf = (ROOT / ".github/workflows/mlb-retrosheet.yml").read_text()
    assert "workflow_dispatch:" in wf and not re.search(r"^\s*#?\s*(schedule:|-\s*cron)", wf, re.M)
    code = (ROOT / "bots/mlb_retrosheet.py").read_text()
    assert set(re.findall(r'_zip\(f?"([a-z]+)/', code)) == {"events", "downloads"}
