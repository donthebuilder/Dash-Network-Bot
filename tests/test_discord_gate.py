"""THE BOT'S OWN DISCORD POSTS ARE OFF BY DEFAULT (2026-12-22, bots/discord_gate.py).

ALL DATA HERE IS TEST DATA. Every webhook is an example.invalid placeholder and urllib.request.urlopen is replaced by a
recorder: nothing is ever sent.

  1. BOT_DISCORD_POSTS unset or `off`: no sender reaches the network, and no "already posted" mark is written.
  2. `on`: each sender reaches the (patched) network.
  3. source scan: a new webhook send in bots/ that does not ask the gate fails here.

Run: PYTHONPATH=. python3 tests/test_discord_gate.py
"""
import ast
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bots"))
sys.path.insert(0, str(ROOT))

import autopsy  # noqa: E402
import discord_gate  # noqa: E402
import discord_post  # noqa: E402
import live_results_tracker as tracker  # noqa: E402
import pen_door_fold as fold  # noqa: E402
import pen_door_watch as pdw  # noqa: E402

HOOK = "https://example.invalid/api/webhooks/TEST/TEST"
WEBHOOKS = {k: HOOK for k in ("DISCORD_WEBHOOK", "DISCORD_LIVE_WEBHOOK", "DISCORD_PENDOOR_WEBHOOK", "PEN_DOOR_OWN_WEBHOOK")}


class Resp:
    status = 204

    def read(self):
        return b'{"id": "TEST"}'


def run_autopsy():
    night = [{"player_id": 1, "game_pk": 1, "game_pick_role": "HR", "name": "TEST Hitter", "actual_ab": 4, "hr_score": 80}]
    with tempfile.TemporaryDirectory() as d, mock.patch.object(autopsy, "load", lambda days: ([("2099-01-01", night)], ["2099-01-01"])), \
            mock.patch.object(autopsy, "PUBLIC_CURRENT", Path(d)), mock.patch.object(autopsy, "OUT", Path(d) / "a.json"), \
            mock.patch.object(sys, "argv", ["autopsy.py"]):
        return autopsy.main()


def run_digest():
    slot = {"name": "TEST Slugger", "game_pick_role": "HR", "player_id": 1, "game_pk": None, "actual_hr": 0, "actual_ab": 4}
    tracker._webhook_transitions({"graded_slots": [slot]}, {"graded_slots": [dict(slot, actual_hr=1)]}, "2099-01-01")


# (name, call, what it returns when the switch is off)
SENDERS = [
    ("discord_post.post", lambda: discord_post.post(HOOK, {"content": "TEST"}), (0, 0)),
    ("tracker._post_discord_payload", lambda: tracker._post_discord_payload({"content": "TEST"}), (0, 0)),
    ("tracker._post_discord", lambda: tracker._post_discord("TEST"), (0, 0)),
    ("tracker._post_discord_file", lambda: tracker._post_discord_file(b"TEST", "t.png", "TEST"), (0, 0)),
    ("tracker._webhook_transitions", run_digest, None),
    ("pen_door_watch._deliver", lambda: pdw._deliver({"content": "TEST"}), (0, 0)),
    ("pen_door_watch.post", lambda: pdw.post("TEST"), (0, 0)),
    ("pen_door_watch.post_embed", lambda: pdw.post_embed("TEST", [("TEST", ["TEST"])]), (0, 0)),
    ("pen_door_fold.publish_game_status", lambda: fold.publish_game_status({}, 1, "2099-01-01", "TEST", ["TEST"], "", [HOOK]), (0, 0)),
    ("pen_door_fold.send_plain", lambda: fold.send_plain([HOOK], {"content": "TEST"}), (0, 0)),
    ("autopsy.main", run_autopsy, 0),
]


class Behaviour(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def fake(req, timeout=None):
            self.calls.append(req.full_url)
            return Resp()
        p = mock.patch.object(urllib.request, "urlopen", fake)
        p.start()
        self.addCleanup(p.stop)

    def env(self, value):
        p = mock.patch.dict(os.environ, WEBHOOKS)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(discord_gate.SWITCH, None)
        os.environ.pop("PEN_DOOR_FOLD_ON", None)
        if value is not None:
            os.environ[discord_gate.SWITCH] = value

    def test_the_switch(self):
        self.assertFalse(discord_gate.discord_posts_on({}))
        for v in ("", "off", "1", "true", "yes"):
            self.assertFalse(discord_gate.discord_posts_on({discord_gate.SWITCH: v}), v)
        for v in ("on", "ON", "On"):
            self.assertTrue(discord_gate.discord_posts_on({discord_gate.SWITCH: v}), v)

    def test_off_sends_nothing(self):
        for value in (None, "off"):
            self.env(value)
            for name, call, returns in SENDERS:
                self.calls.clear()
                out = io.StringIO()
                with redirect_stdout(out):
                    got = call()
                self.assertEqual(self.calls, [], f"{name} sent with the switch {value!r}")
                self.assertEqual(got, returns, name)
                self.assertEqual(out.getvalue().count(discord_gate.SWITCH), 1, f"{name}: one skip line, got {out.getvalue()!r}")

    def test_on_reaches_the_network(self):
        self.env("on")
        for name, call, _returns in SENDERS:
            self.calls.clear()
            with redirect_stdout(io.StringIO()):
                call()
            self.assertTrue(self.calls, f"{name} did not send with the switch on")

    def test_off_leaves_no_posted_mark(self):
        self.env(None)
        board = [{"game_time": "2099-01-01T23:00:00Z", "game_pick_role": "HR", "player_id": 1, "name": "TEST"}]
        with mock.patch.object(tracker, "_load_board_state", lambda: {}), \
                mock.patch.object(tracker, "_save_board_state") as save, redirect_stdout(io.StringIO()):
            self.assertIsNone(tracker.post_pregame_board(board, "2099-01-01"))
        save.assert_not_called()
        st = {}
        with redirect_stdout(io.StringIO()):
            fold.publish_game_status(st, 1, "2099-01-01", "TEST", ["TEST"], "", [HOOK])
        self.assertEqual(st, {})
        with mock.patch.object(pdw, "load_state") as load, mock.patch.object(pdw, "save_state") as keep, \
                mock.patch.object(pdw, "get_json") as read, redirect_stdout(io.StringIO()):
            self.assertEqual(pdw.main(), 0)          # green run, nothing read, nothing marked
        for m in (load, keep, read):
            m.assert_not_called()


# ── the source scan ─────────────────────────────────────────────────────────
# The functions that put bytes on a webhook. A reference to one of them must sit behind the gate, unless it is inside another of them.
TRANSPORTS = {"discord_post": {"send"}, "pen_door_fold": {"_call", "upsert_message"}}
GATES = {"posts_allowed", "discord_posts_on"}


def _is_gate(node) -> bool:
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in GATES for n in ast.walk(node))


def _behind_gate(ref, chain) -> bool:
    """chain = ref's ancestors, outermost first. True when an enclosing `if` asks the gate, or an earlier top-level
    `if not <gate>: return` of the same function does."""
    for i, node in enumerate(chain):
        after = chain[i + 1] if i + 1 < len(chain) else ref
        if isinstance(node, ast.If) and after in node.body and _is_gate(node.test) \
                and not any(isinstance(n, ast.Not) for n in ast.walk(node.test)):
            return True
    funcs = [n for n in chain if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for stmt in (funcs[-1].body if funcs else []):
        if (stmt.lineno < ref.lineno and isinstance(stmt, ast.If) and isinstance(stmt.test, ast.UnaryOp)
                and isinstance(stmt.test.op, ast.Not) and _is_gate(stmt.test.operand) and isinstance(stmt.body[-1], ast.Return)):
            return True
    return False


def scan(source: str, module: str) -> list[str]:
    """Every ungated webhook send in one file, as 'module:line why'."""
    tree = ast.parse(source)
    aliases, bad = {m: {m} for m in TRANSPORTS}, []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[-1] in TRANSPORTS:
                    aliases[a.name.split(".")[-1]].add(a.asname or a.name)
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name in TRANSPORTS:                                      # from bots import discord_post [as x]
                    aliases[a.name].add(a.asname or a.name)
                elif a.name in TRANSPORTS.get((n.module or "").split(".")[-1], ()):
                    bad.append(f"{module}:{n.lineno} imports {a.name} by name (import the module instead)")
    text = source.lower()
    talks = "discord" in text or "webhook" in text

    def visit(node, chain):
        fn = next((c.name for c in reversed(chain) if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef))), "")
        inside = fn in TRANSPORTS.get(module, ())
        hit = ""
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            for mod, names in TRANSPORTS.items():
                if node.value.id in aliases[mod] and node.attr in names:
                    hit = f"{mod}.{node.attr}"
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in TRANSPORTS.get(module, ()):
            hit = f"{module}.{node.id}"
        if hit and not inside and not _behind_gate(node, chain):
            bad.append(f"{module}:{node.lineno} {hit} without the gate")
        if talks and not inside and isinstance(node, ast.Call):   # a hand-rolled POST, past the transports
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            kw = {k.arg for k in node.keywords}
            raw = (name == "Request" and (kw & {"data", "method"} or len(node.args) > 1)) or (name == "urlopen" and "data" in kw) \
                or (name in ("post", "put", "patch") and getattr(getattr(node.func, "value", None), "id", "") in ("requests", "httpx"))
            if raw and not _behind_gate(node, chain):
                bad.append(f"{module}:{node.lineno} a POST of its own without the gate")
        for child in ast.iter_child_nodes(node):
            visit(child, chain + [node])
    visit(tree, [])
    return bad


class SourceScan(unittest.TestCase):
    def test_every_webhook_send_in_bots_is_gated(self):
        bad = []
        for p in sorted((ROOT / "bots").rglob("*.py")):
            bad += scan(p.read_text(encoding="utf-8"), p.stem)
        self.assertEqual(bad, [], "\n".join(bad))

    def test_the_scan_catches_a_new_sender(self):
        for src in (
            "import discord_post\ndef f(u):\n    discord_post.send(u, b'')\n",
            "import discord_post as dp\ndef f(u):\n    dp.send(u, b'')\n",
            "from discord_post import send\n",
            "import urllib.request\ndef f(DISCORD_WEBHOOK):\n    urllib.request.urlopen(urllib.request.Request(DISCORD_WEBHOOK, data=b''))\n",
            "import requests\ndef f(webhook):\n    requests.post(webhook, json={})\n",
            "import discord_post, discord_gate\ndef f(u):\n    if discord_gate.posts_allowed('a'):\n        pass\n    discord_post.send(u, b'')\n",
            "import discord_post, discord_gate\ndef f(u):\n    if not discord_gate.posts_allowed('a'):\n        discord_post.send(u, b'')\n",
        ):
            self.assertTrue(scan(src, "new_bot"), src)
        for src in (
            "import discord_post, discord_gate\ndef f(u):\n    if u and discord_gate.posts_allowed('a'):\n        discord_post.send(u, b'')\n",
            "import discord_post, discord_gate\ndef f(u):\n    if not discord_gate.posts_allowed('a'):\n        return 0, 0\n    discord_post.send(u, b'')\n",
        ):
            self.assertEqual(scan(src, "new_bot"), [], src)


if __name__ == "__main__":
    unittest.main()
