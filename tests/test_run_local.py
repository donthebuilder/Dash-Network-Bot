"""RUN THE BOT WITHOUT GITHUB (2026-12-22, scripts/run_local.py). It lists every workflow and prints commands; it must never run one. Holds: every
workflow, step and schedule line is read; times are right in Eastern; every step that pushes is left out of --run; what --run prints is valid bash that
works only in a throwaway copy with pushes off; no secret's value is ever printed. Reads only this repo; TEST values only.

Run: python3 tests/test_run_local.py
"""
import contextlib
import io
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import harness  # noqa: E402
import run_local as rl  # noqa: E402


def _out(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = rl.main(argv)
    return rc, buf.getvalue()


def test_every_workflow_reads_whole():
    for name in harness.workflow_files():
        wf, text = rl.load(name)
        live = [x for x in text.split("\n") if not x.lstrip().startswith("#")]
        assert len(rl.crons(wf)) == sum(bool(re.match(r"\s*-\s*cron\s*:", x)) for x in live), f"{name}: a schedule line was lost"
        steps = [s for j in wf["jobs"].values() for s in j["steps"]]
        for key in ("run", "uses"):
            want = sum(bool(re.match(rf"\s+(- )?{key}:\s*(?!\$\{{\{{)\S", x)) for x in live)   # "run: ${{ ... }}" is a job's output, not a step
            assert sum(key in s for s in steps) == want, f"{name}: a '{key}' step was lost"
        assert (harness.workflow_state(name) == "live") == bool(rl.crons(wf)), name


def test_the_reader_agrees_with_a_real_yaml_reader_when_there_is_one():
    try:
        import yaml
    except ImportError:
        return
    for name in harness.workflow_files():
        mine, text = rl.load(name)
        real = yaml.safe_load(text)
        for job, j in real["jobs"].items():
            for a, b in zip(mine["jobs"][job]["steps"], j["steps"]):
                assert set(a) == set(b), f"{name} {job}: {set(a) ^ set(b)}"
                for k in ("run", "name", "uses", "if", "working-directory"):
                    assert str(a.get(k, "")).strip() == str(b.get(k, "")).strip(), f"{name} {job} {k}"
                assert set(a.get("env") or {}) == set(b.get("env") or {}), f"{name} {job} env"


def test_a_line_it_does_not_understand_is_an_error():
    try:
        rl.parse("jobs:\n  a:\n    steps:\n      - run: x\n      what is this\n")
    except ValueError:
        return
    raise AssertionError("a line was skipped quietly")


def test_times_in_eastern():
    for expr, off, want in [
        ("15 12 * * *", 5, "7:15 AM, every day"), ("15 12 * * *", 4, "8:15 AM, every day"),
        ("33 5 * * 5", 5, "Fri 12:33 AM"), ("33 3 * * 1", 5, "Sun 10:33 PM"),
        ("8,23,38,53 14-23 * * 4", 5, "every 15 min, Thu 9:08 AM to 6:53 PM"),
        ("20 12-23 * * *", 5, "hourly, 7:20 AM to 6:20 PM, every day"),
        ("3 15 * 11,12 6", 5, "Sat in Nov, Dec 10:03 AM"),
    ]:
        assert rl.in_eastern(expr, off) == want, (expr, rl.in_eastern(expr, off))
    for bad in ("* * * *", "60 * * * *", "* * * JAN *"):
        try:
            rl.cron_fields(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_the_list_names_every_workflow_and_runs_nothing():
    trapped = []
    real = subprocess.Popen, os.system
    subprocess.Popen = lambda *a, **k: trapped.append(a)
    os.system = lambda *a: trapped.append(a)
    os.environ["DATA_SEAL_KEY"] = "TEST-secret-value"
    try:
        rc, text = _out([])
        rcs = [_out(["--run", n]) for n in harness.workflow_files()]
    finally:
        subprocess.Popen, os.system = real
        del os.environ["DATA_SEAL_KEY"]
    assert not trapped and rc == 0 and all(r == 0 for r, _ in rcs)
    for name in harness.workflow_files():
        assert re.search(rf"^{re.escape(name)}   ", text, re.M), name
    n = len(harness.workflow_files())
    assert f"{n} workflows:" in text and f"has {n}." in text
    assert "TEST-secret-value" not in text + "".join(t for _, t in rcs), "names only, never a value"
    assert _out(["--run"])[0] == 2 and _out(["nope"])[0] == 2 and _out(["--go"])[0] == 2


def test_a_step_that_writes_to_github_is_never_printed_as_a_command():
    assert {"publish_data.sh", "push_data_files.sh"} <= set(rl.pushing_scripts())
    for bad in ("git push origin HEAD:x", "git -C _data push -q", "bash .github/scripts/publish_data.sh", "gh workflow run nfl.yml"):
        assert rl.writes_to_github(bad), bad
    assert not rl.writes_to_github("# git push\npython3 bots/x.py")
    left = 0
    for name in harness.workflow_files():
        text = rl.script(name)
        live = "\n".join(x for x in text.split("\n") if not x.lstrip().startswith("#"))
        assert not re.search(r"\bgit\b[^\n|;&]*\bpush\b(?! origin pushes-are-off)", live.replace("remote set-url --push origin pushes-are-off", "")), name
        for s in rl.pushing_scripts():
            assert s not in live, f"{name}: {s}"
        assert "git config --global" not in live, name
        left += text.count("# LEFT OUT:")
    assert left >= 14, left


def test_what_it_prints_is_valid_bash_in_a_copy_with_pushes_off():
    for name in harness.workflow_files():
        text = rl.script(name)
        r = subprocess.run(["bash", "-n"], input=text, text=True, capture_output=True)
        assert r.returncode == 0, f"{name}: {r.stderr[:300]}"
        first = text.index("\n(\n") if "\n(\n" in text else len(text)
        assert 0 < text.index("set-url --push origin pushes-are-off") < first, name
        assert text.count('cd "${GITHUB_WORKSPACE:?make the copy first}"') == len(re.findall(r"^\($", text, re.M)), f"{name}: every step stops when the copy was not made"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"run_local: {len(tests)} checks passed")
