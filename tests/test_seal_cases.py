"""THE SHARED SEAL LIST (2026-11-29, the site's gates:leaks: "one shared seal list, same fingerprint pinned in both repos").

tests/fixtures/seal_cases.json is BYTE-IDENTICAL to the site repo's scripts/fixtures/seal-cases.json; the site runs every case through
lib/data/sealed.js sealClass (scripts/check-seal-cases.mjs), this runs every case through bots/sealed_data.py seal_class. A case changes in BOTH
repos in the same sitting, and both pin the file's sha256. Names starting TEST_ are test data.
"""
import hashlib
import json
import re
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bots"))
import sealed_data  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "seal_cases.json"
SCRIPT = ROOT / ".github" / "scripts" / "seal_data.sh"
PINNED = "544ca54d9ff291ca170b82d3c1fb134339afd16fcc52982e464bc1958b41e79d"


def test_the_case_table_is_the_pinned_one():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == PINNED, "seal_cases.json changed: change the site's copy and both pins together"


def test_every_case_gets_its_class_from_the_bots_lists():
    cases = json.loads(FIXTURE.read_text())["cases"]
    wrong = [f"{c['name']}: bot says {sealed_data.seal_class(c['name'])}, table says {c['class']}" for c in cases if sealed_data.seal_class(c["name"]) != c["class"]]
    assert wrong == []
    assert {c["class"] for c in cases} == {"always", "while_live", "plain", "unclassified"}


def test_the_shell_and_python_plain_lists_are_the_same():
    sh = SCRIPT.read_text().split("PLAIN_RE='", 1)[1].split("'", 1)[0]
    assert sh == sealed_data.PLAIN_RE.pattern


def test_every_file_the_publish_list_names_is_classified():
    """A file the publish step can stage with no class would be sealed by default and 404 for every reader of its plain copy."""
    pub = (ROOT / ".github" / "scripts" / "publish_data.sh").read_text().splitlines()[34:240]
    names = set()
    for line in pub:
        line = line.split("#", 1)[0]
        names.update(re.findall(r"[A-Za-z0-9_.${}-]+\.(?:jsonl|json|txt)\b", line))
    names = {n.replace("${_t}", "ARI") for n in names}
    assert len(names) > 40
    assert [n for n in sorted(names) if sealed_data.seal_class(n) == "unclassified"] == []


def _run(cmd, key, cwd):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    if key:
        env["DATA_SEAL_KEY"] = key
    return subprocess.run(["bash", "-c", cmd], cwd=cwd, env=env, capture_output=True, text=True)


def test_an_unclassified_file_is_sealed_by_default(tmp_path):
    key = secrets.token_hex(64)
    (tmp_path / "TEST_brand_new_board.json").write_text('{"TEST": "a new file nobody classified"}\n')
    (tmp_path / "nfl_field_ARI.json").write_text('{"TEST": "plain"}\n')
    r = _run(f'source "{SCRIPT}"; SEAL_CUTOFF=2026-11-10 seal_tree "{tmp_path}"', key, tmp_path)
    assert r.returncode == 0, r.stderr
    names = {p.name for p in tmp_path.iterdir()}
    assert "TEST_brand_new_board.json.sealed" in names and "TEST_brand_new_board.json" not in names
    assert "nfl_field_ARI.json" in names and "nfl_field_ARI.json.sealed" not in names
    assert "SEALED by default" in r.stderr
