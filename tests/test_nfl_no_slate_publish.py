"""A run with results to grade and no slate to price still publishes the grades (2026-12-28).

What would have happened: after Week 18's last game, until the league's data lists the wild card round (and again after every round and the Super
Bowl), nfl_bot.py stops early and writes no nfl_week.json. The verify step refused any run without that file, the publish step never ran, and the
grades the same run had just made were lost.

TEST DATA only: every club, id and number below is made up. The REAL nfl_bot.main(), verify_nfl_slate.py and publish_data.sh run; the publish goes to a
throw-away local "origin". Nothing is fetched from or pushed to GitHub.

Run: python3 -m pytest tests/test_nfl_no_slate_publish.py -q
"""
import datetime as dt
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bots" / "nfl"))
import nfl_bot as nb  # noqa: E402
import nfl_espn  # noqa: E402

SCRIPTS = ROOT / ".github" / "scripts"
CUR = "public/data/current"
TEST_SLATE = {"TEST": "slate", "mode": "week", "week": 18, "players": [{"player_id": "P1"}], "games": [{"home": "AAA", "away": "BBB"}]}


def run_bot(monkeypatch, tmp_path, *args, weeks=(None, 18), near=True, games=None):
    """nfl_bot.main() with a TEST schedule answer. Returns (exit code, what it said about the slate, the files it wrote)."""
    out, said = tmp_path / "out", tmp_path / "gh_output"
    said.write_text("")
    monkeypatch.setenv("GITHUB_OUTPUT", str(said))
    monkeypatch.setattr(nb, "schedule_weeks", lambda season: weeks)
    monkeypatch.setattr(nb, "_regular_season_is_near", lambda season: near)
    if games is not None:
        monkeypatch.setattr(nfl_espn, "fetch", lambda **k: games)
    monkeypatch.setattr(sys, "argv", ["nfl_bot.py", "--mode", "week", "--season", "2099", "--out", str(out), "--prefix", "nfl_", *args])
    rc = nb.main()
    return rc, said.read_text(), sorted(p.name for p in out.iterdir())


def test_after_the_last_listed_game_the_bot_says_no_slate_and_writes_nothing(monkeypatch, tmp_path, capsys):
    rc, said, files = run_bot(monkeypatch, tmp_path)
    assert (rc, said, files) == (0, "slate=none\n", [])
    assert "no slate to price" in capsys.readouterr().out


def test_a_round_with_no_clubs_yet_is_no_slate(monkeypatch, tmp_path, capsys):
    tbd = [{"game_id": str(i), "home": "TBD", "away": "TBD"} for i in range(6)]
    rc, said, files = run_bot(monkeypatch, tmp_path, weeks=(19, 18), games=tbd)
    assert (rc, said, files) == (0, "slate=none\n", [])
    assert "Wild Card" in capsys.readouterr().out


def test_no_games_from_espn_at_all_still_fails_the_run(monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="no games"):      # a failed read, not a round with no clubs
        run_bot(monkeypatch, tmp_path, weeks=(19, 18), games=[])


def test_a_schedule_that_cannot_be_read_is_not_called_the_end_of_the_season(monkeypatch, tmp_path):
    rc, said, files = run_bot(monkeypatch, tmp_path, weeks=(None, None))
    assert (rc, said, files) == (0, "slate=unreadable\n", [])


def test_no_game_logs_never_replace_the_published_ones(tmp_path):
    assert nb.nfl_gamelog.write({}, tmp_path, "nfl_") is None and list(tmp_path.iterdir()) == []
    logs = {"P1": {"log": [{"s": 2098, "w": 18}], "rates": {}}}
    assert json.loads(nb.nfl_gamelog.write(logs, tmp_path, "nfl_").read_text())["logs"] == logs


def verify(cur: Path, slate: str):
    r = subprocess.run([sys.executable, str(SCRIPTS / "verify_nfl_slate.py"), "--dir", str(cur), "--slate", slate], capture_output=True, text=True)
    return r.returncode, r.stdout


def test_what_may_be_published(tmp_path):
    assert verify(tmp_path, "none")[0] == 0 and "NO SLATE TO PRICE" in verify(tmp_path, "none")[1]
    for said in ("built", "unreadable", ""):
        assert verify(tmp_path, said)[0] == 1, said                     # no slate file and no reason for it: refused, as before
    week = tmp_path / "nfl_week.json"
    week.write_text(json.dumps(TEST_SLATE))
    assert verify(tmp_path, "built")[0] == 0
    assert verify(tmp_path, "none")[0] == 1                             # says there is none, and there is one
    week.write_text(json.dumps({**TEST_SLATE, "players": []}))
    assert verify(tmp_path, "built")[0] == 1
    week.write_text(json.dumps({**TEST_SLATE, "games": [{"home": "TBD", "away": "TBD"}]}))
    assert verify(tmp_path, "built")[0] == 1


def test_the_workflow_is_wired():
    y = (ROOT / ".github/workflows/nfl.yml").read_text()
    step = lambda name: re.search(rf"      - name: {name}\n(.*?)(?=\n      - name: |\Z)", y, re.S).group(1)
    assert "id: slate" in step("Build slate")
    assert "verify_nfl_slate.py" in step("Verify payload") and "steps.slate.outputs.slate" in step("Verify payload")
    for needs_a_slate in ("Build next week", "Fetch NFL odds"):
        assert "steps.slate.outputs.slate == 'built'" in step(needs_a_slate), needs_a_slate
    for grades in ("Grade the card", "TD board log", "Publish to data branch"):
        assert "steps.slate" not in step(grades), f"{grades} must not wait for a slate"


def test_the_grades_go_out_and_the_published_slate_stays(tmp_path):
    key = secrets.token_hex(64)      # a throw-away key for this test
    env = {**os.environ, "DATA_SEAL_KEY": key, **{f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "t"), ("EMAIL", "t@t"))}}

    def sh(*cmd, cwd=tmp_path):
        r = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True, text=True)
        assert r.returncode == 0, (cmd, r.stdout[-600:], r.stderr[-600:])
        return r.stdout

    origin, seed = tmp_path / "origin.git", tmp_path / "seed"
    sh("git", "init", "-q", "--bare", "-b", "main", origin)
    sh("git", "clone", "-q", origin, seed)
    shutil.copytree(SCRIPTS, seed / ".github/scripts")
    (seed / ".gitignore").write_text("public/data/\n")
    sh("git", "add", ".github", ".gitignore", cwd=seed)
    sh("git", "commit", "-qm", "main", cwd=seed)
    sh("git", "push", "-q", "origin", "HEAD:main", cwd=seed)

    def runner(name, files):
        w = tmp_path / name
        sh("git", "clone", "-q", origin, w)
        (w / CUR).mkdir(parents=True)
        for n, body in files.items():
            (w / CUR / n).write_text(json.dumps(body))
        return w

    def published(name):
        got, plain = tmp_path / "got.sealed", tmp_path / "got"
        got.write_text(sh("git", "--git-dir", origin, "show", f"data:{CUR}/{name}.sealed"))
        sh("bash", SCRIPTS / "seal_data.sh", "unseal", got, plain)
        return json.loads(plain.read_text())

    # Week 18's last build: the slate, and results with the night game still open
    first = runner("w1", {"nfl_week.json": TEST_SLATE, "nfl_results.json": {"TEST": "results", "week": 18, "lines": {"P1": {"TD": 0}}}})
    sh("bash", ".github/scripts/publish_data.sh", "TEST", cwd=first)
    # the run after the last game: no slate, the final grades
    last = runner("w2", {"nfl_results.json": {"TEST": "results", "week": 18, "lines": {"P1": {"TD": 0}, "P2": {"TD": 2}}}})
    assert verify(last / CUR, "none")[0] == 0
    sh("bash", ".github/scripts/publish_data.sh", "TEST", cwd=last)
    assert published("nfl_results.json")["lines"]["P2"] == {"TD": 2}
    assert published("nfl_week.json") == TEST_SLATE


def test_saturday_games_have_pregame_slots_in_december_and_january():
    y = (ROOT / ".github/workflows/nfl.yml").read_text()
    crons = re.findall(r'^    - cron: "(8,23,38,53 [^"]+)"', y, re.M)      # the gated slots, by their minutes (the gate step reads the same prefix)

    def covered(when):
        for c in crons:
            _, hours, _, months, days = c.split()
            a, _, b = hours.partition("-")
            if (int(a) <= when.hour <= int(b or a) and (months == "*" or str(when.month) in months.split(",")) and str(when.isoweekday() % 7) in days.split(",")):
                return True
        return False
    kick = dt.datetime(2027, 1, 16, 21, 30)                                  # a Saturday, 4:30pm ET
    for mins in (120, 60, 15):
        assert covered(kick - dt.timedelta(minutes=mins))
        assert covered(dt.datetime(2027, 1, 17, 1, 15) - dt.timedelta(minutes=mins))    # 8:15pm ET is Sunday in UTC
    assert not covered(dt.datetime(2026, 10, 10, 20, 0)), "no Saturday slots before December"
