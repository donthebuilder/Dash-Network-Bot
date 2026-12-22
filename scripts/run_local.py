#!/usr/bin/env python3
"""RUN THE BOT WITHOUT GITHUB (2026-12-22). For an outage: what GitHub Actions would run, listed, and written out as commands for a laptop.

  python3 scripts/run_local.py                 every workflow: when it runs (Eastern), what its steps run, the secret names it needs
  python3 scripts/run_local.py nfl.yml         the same for one workflow
  python3 scripts/run_local.py --run nfl.yml   PRINT the commands to run that workflow's steps here, in order

IT ONLY EVER PRINTS. It runs no step, starts nothing, sends nothing and puts nothing on a schedule. What --run prints works in a throwaway copy of this
repo whose pushes are turned off, and every step that writes to GitHub is left out (shown as comments). tests/test_run_local.py holds this.
"""
import datetime as dt
import os
import re
import shlex
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness  # noqa: E402

ROOT = harness.ROOT
WF_DIR = os.path.join(ROOT, ".github", "workflows")
REPO_SLUG = "donthebuilder/dash-network-bot"
ET = ZoneInfo("America/New_York")


# ---------------------------------------------------------------- the workflow file (the part of YAML these files use; no package needed)
def _strip_comment(s):
    quote = None
    for i, ch in enumerate(s):
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'" and (i == 0 or s[i - 1] in " :[,{-"):
            quote = ch
        elif ch == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i].rstrip()
    return s.rstrip()


def _scalar(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(s) >= 2 and s[0] == s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        return [_scalar(x) for x in s[1:-1].split(",") if x.strip()]
    return s


_KEY = re.compile(r"^([A-Za-z_][\w.-]*|\"[^\"]+\"|'[^']+')\s*:(?:\s+(.*))?$")


def parse(text):
    """The file as dicts, lists and strings (every plain value stays a string). Raises on a line it does not understand: a step is never lost quietly."""
    lines = text.split("\n")

    def indent(s):
        return len(s) - len(s.lstrip(" "))

    def skip(i):
        while i < len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith("#")):
            i += 1
        return i

    def block(i, parent, style):
        body = []
        while i < len(lines) and (not lines[i].strip() or indent(lines[i]) > parent):
            body.append(lines[i])
            i += 1
        while body and not body[-1].strip():
            body.pop()
        pad = min((indent(b) for b in body if b.strip()), default=0)
        body = [b[pad:] for b in body]
        out = " ".join(b.strip() for b in body) if style[0] == ">" else "\n".join(body)
        return (out if style.endswith("-") else out + "\n"), i

    def value(rest, i, own):
        """The value after `key:` or `- ` on line i-1, whose key sits at column `own`."""
        rest = _strip_comment(rest or "")
        if re.fullmatch(r"[|>][+-]?", rest):
            return block(i, own, rest)
        if rest:
            return _scalar(rest), i
        j = skip(i)
        if j < len(lines) and (indent(lines[j]) > own or (indent(lines[j]) == own and lines[j].lstrip().startswith("- "))):
            return node(j, indent(lines[j]))
        return "", i

    def node(i, col):
        i = skip(i)
        if lines[i].lstrip().startswith("- "):
            out = []
            while True:
                i = skip(i)
                if i >= len(lines) or indent(lines[i]) != col or not lines[i].lstrip().startswith("- "):
                    return out, i
                item = lines[i][col + 2:]
                if _KEY.match(_strip_comment(item).strip()):
                    lines[i] = " " * (col + 2) + item   # "- name: x" is a mapping two columns in
                    v, i = node(i, col + 2 + indent(item))
                else:
                    v, i = value(item, i + 1, col)
                out.append(v)
        out = {}
        while True:
            i = skip(i)
            if i >= len(lines) or indent(lines[i]) < col:
                return out, i
            m = _KEY.match(lines[i].strip())
            if indent(lines[i]) != col or not m:
                raise ValueError(f"line {i + 1} is not understood: {lines[i].strip()[:80]}")
            v, i = value(m.group(2), i + 1, col)
            out[_scalar(m.group(1))] = v

    return node(0, 0)[0]


def load(name):
    with open(os.path.join(WF_DIR, name), encoding="utf-8") as f:
        text = f.read()
    return parse(text), text


def crons(wf):
    on = wf.get("on")
    sched = on.get("schedule") if isinstance(on, dict) else None
    return [s["cron"] for s in sched] if isinstance(sched, list) else []


# ---------------------------------------------------------------- times in Eastern
_LIMITS = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
_DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def cron_fields(expr):
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"cron {expr!r} does not have five fields")
    out = []
    for i, (text, (lo, hi)) in enumerate(zip(parts, _LIMITS)):
        got = set()
        for p in text.split(","):
            m = re.fullmatch(r"(?:\*|(\d+)(?:-(\d+))?)(?:/(\d+))?", p)
            if not m:
                raise ValueError(f"cron field {text!r} is not understood")
            step = int(m.group(3) or 1)
            a = lo if m.group(1) is None else int(m.group(1))
            b = (6 if i == 4 else hi) if m.group(1) is None else int(m.group(2)) if m.group(2) else hi if m.group(3) else a
            if step < 1 or a < lo or b > hi or a > b:
                raise ValueError(f"cron field {text!r} is out of range")
            got |= {v % 7 if i == 4 else v for v in range(a, b + 1, step)}
        out.append(sorted(got))
    return out, parts[2] == "*", parts[4] == "*"


def et_offset(now=None):
    """Hours Eastern is behind UTC: 5 in winter, 4 in summer."""
    now = now or dt.datetime.now(dt.timezone.utc)
    return int(-now.astimezone(ET).utcoffset().total_seconds() // 3600)


def _runs(nums, wrap=0):
    out = []
    for v in sorted(set(nums)):
        if out and v == out[-1][1] + 1:
            out[-1][1] = v
        else:
            out.append([v, v])
    if wrap and len(out) > 1 and out[0][0] == 0 and out[-1][1] == wrap - 1:
        tail = out.pop()
        out = out[1:] + [[tail[0], out[0][1]]]
    return out


def in_eastern(expr, offset):
    """A UTC schedule in plain Eastern words, for a clock `offset` hours behind UTC."""
    (mins, hours, doms, months, dows), any_dom, any_dow = cron_fields(expr)

    def clock(h, m):
        return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"

    gaps = {(mins[i] - mins[i - 1]) % 60 for i in range(len(mins))}
    often = ("every minute" if len(mins) == 60 else "" if len(mins) == 1 else f"every {gaps.pop()} min" if len(gaps) == 1
             else "at " + " ".join(f":{m:02d}" for m in mins))

    def words(hs, wrap=0):
        return " and ".join(clock(a, mins[0]) if len(mins) == 1 and a == b else f"{clock(a, mins[0])} to {clock(b, mins[-1])}" for a, b in _runs(hs, wrap))

    lead = f"{often}, " if often else "hourly, " if len(hours) > 1 else ""
    if any_dom and any_dow and len(months) == 12:
        if len(hours) == 24:
            return f"{often or f'hourly at :{mins[0]:02d}'}, all day, every day"
        return f"{lead}{words([(h - offset) % 24 for h in hours], 24)}, every day"
    parts = []
    for shift in (-1, 0):   # the UTC hours before `offset` are still the evening before in the East
        hs = [h for h in hours if (-1 if h < offset else 0) == shift]
        if not hs:
            continue
        w = []
        if not any_dow:
            w.append(", ".join(_DAYS[a] if a == b else f"{_DAYS[a]} to {_DAYS[b]}" for a, b in _runs([(d + shift) % 7 for d in dows])))
        if not any_dom:
            w.append(", ".join(f"{_MONTHS[x.month - 1]} {x.day}" for x in (dt.date(2027, mo, d) + dt.timedelta(days=shift) for mo in months for d in doms)))
        elif len(months) < 12:
            w.append("in " + ", ".join(_MONTHS[m - 1] for m in months))
        parts.append(f"{' '.join(w)} {words([(h - offset) % 24 for h in hs])}")
    return lead + ", then ".join(parts)


# ---------------------------------------------------------------- what a step does
def pushing_scripts():
    d = os.path.join(ROOT, ".github", "scripts")
    out = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".sh"):
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                if re.search(r"^[^#\n]*\bgit push\b", fh.read(), re.M):
                    out.append(f)
    return out


def writes_to_github(run, pushers=None):
    """Why this step is left out of --run, or ''. A push in its own text, a repo script that pushes, or the gh tool / GitHub's API written to."""
    code = "\n".join(line for line in run.split("\n") if not line.lstrip().startswith("#"))
    if re.search(r"\bgit\b[^\n|;&]*\bpush\b", code):
        return "it pushes to GitHub"
    for s in pushers if pushers is not None else pushing_scripts():
        if s in code:
            return f"{s} pushes to GitHub"
    if re.search(r"\bgh\s+(api|workflow|run|pr|release|issue)\b", code) or re.search(r"curl[^\n]*(-X|--request)\s*(POST|PUT|PATCH|DELETE)[^\n]*api\.github", code):
        return "it writes through GitHub's API"
    return ""


def commands(run):
    """The program lines of a step, for the list: python, bash, node and pip calls, and a push."""
    joined = re.sub(r"\\\n\s*", " ", run)
    out = []
    for line in joined.split("\n"):
        if line.lstrip().startswith("#"):
            continue
        for m in re.finditer(r"(?:^|[\s;(&|])((?:python3?|bash|node|pip)\s+(?!-c\b|-\s)[^|;&>)\"]+(?:\"[^\"]*\"[^|;&>)\"]*)*|git\s+(?:-C \S+\s+)?push\b[^|;&]*)", line):
            out.append(" ".join(m.group(1).split()))
    return out


def names_in(text, kind):
    return sorted(set(re.findall(rf"\b{kind}\.([A-Z][A-Z0-9_]*)", "\n".join(x for x in text.split("\n") if not x.lstrip().startswith("#")))))


def describe(name, what, offset):
    wf, text = load(name)
    state = harness.workflow_state(name)
    out = [f"{name}   {what}"]
    for c in crons(wf):
        out.append(f"   when     {in_eastern(c, offset)}")
    if not crons(wf):
        out.append(f"   when     {'its schedule is switched off (off season)' if state == 'off' else 'on a code change' if state == 'ci' else 'only by hand'}")
    pushers = pushing_scripts()
    for job, j in wf["jobs"].items():
        for i, s in enumerate(j.get("steps", []), 1):
            if "run" not in s:
                continue
            does = commands(s["run"]) or [f"shell, {len(s['run'].strip().splitlines())} line(s)"]
            left = writes_to_github(s["run"], pushers)
            out.append(f"   {job} {i}. {s.get('name') or s.get('id') or 'step'}{'   [WRITES TO GITHUB]' if left else ''}")
            out += [f"        {c}" for c in does]
    sec = names_in(text, "secrets")
    out.append(f"   secrets  {', '.join(sec) or 'none'}")
    var = names_in(text, "vars")
    if var:
        out.append(f"   settings {', '.join(var)}")
    return "\n".join(out)


# ---------------------------------------------------------------- --run: the commands, printed
_SIMPLE = {"github.token": "$GITHUB_TOKEN", "github.repository": "$GITHUB_REPOSITORY", "github.workspace": "$GITHUB_WORKSPACE", "github.run_id": "$GITHUB_RUN_ID",
           "github.run_attempt": "1", "github.ref_name": "main", "github.event_name": "workflow_dispatch", "github.event.schedule": ""}


def fill(text):
    """GitHub's ${{ }} values: the plain ones as shell names, the rest left as they are for a person to fill in."""
    def one(m):
        e = m.group(1).strip()
        if e in _SIMPLE:
            return _SIMPLE[e]
        s = re.fullmatch(r"(?:secrets|vars|env)\.([A-Z][A-Z0-9_]*)", e)
        return "${" + s.group(1) + ":-}" if s else m.group(0)
    return re.sub(r"\$\{\{(.*?)\}\}", one, text)


def unfilled(text):
    return sorted(set(re.findall(r"\$\{\{.*?\}\}", text)))


def _export(env):
    out = []
    for k, v in (env or {}).items():
        v = fill(str(v))
        q = v.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`")
        out.append(f'export {k}="{q}"')
    return out


def _comment(text):
    return [f"#   {line}".rstrip() for line in text.rstrip("\n").split("\n")]


def script(name):
    """The whole printed script for one workflow."""
    wf, text = load(name)
    sec = [s for s in names_in(text, "secrets") if s != "GITHUB_TOKEN"]
    pushers = pushing_scripts()
    out = [f"# {name}, as commands for this computer. READ IT FIRST. Then open a terminal, type  bash  and paste it a step at a time.",
           "# Nothing here has been run. Steps that write to GitHub are left out and shown as comments.",
           f"# Set these first, in the same window: {', '.join(sec) or 'none needed'}"]
    if [s for s in sec if re.search(r"WEBHOOK|TWITTER|CRON_SECRET|SERVICE_ROLE", s)]:
        out.append("# CAREFUL: with its keys set, this one can post or write outside this computer. Leave those keys unset to keep it quiet.")
    out += ["", "# A throwaway copy with pushes turned off, so nothing touches the real folder or GitHub.", 'WORK="$(mktemp -d)"',
            f'git clone -q -b main {shlex.quote(ROOT)} "$WORK/bot" \\',
            f'  && git -C "$WORK/bot" remote set-url origin https://github.com/{REPO_SLUG}.git \\',
            '  && git -C "$WORK/bot" remote set-url --push origin pushes-are-off \\',
            '  && python3 -m venv "$WORK/py" && . "$WORK/py/bin/activate" \\',
            '  && export GITHUB_WORKSPACE="$WORK/bot"   # every step below stops if this did not finish. GitHub uses Python 3.11',
            "export GITHUB_ACTIONS=true   # without it the results tracker commits and pushes by itself",
            f'export GITHUB_REPOSITORY={REPO_SLUG} GITHUB_RUN_ID=local GITHUB_TOKEN="${{GITHUB_TOKEN:-}}"',
            'export GITHUB_OUTPUT="$WORK/output" GITHUB_ENV="$WORK/env" GITHUB_STEP_SUMMARY="$WORK/summary"; touch "$GITHUB_OUTPUT" "$GITHUB_ENV" "$GITHUB_STEP_SUMMARY"']
    out += _export(wf.get("env") if isinstance(wf.get("env"), dict) else {})
    for job, j in wf["jobs"].items():
        out += ["", f"# ================ job: {job}"]
        if j.get("if"):
            out.append(f"# GitHub runs this job only when: {' '.join(str(j['if']).split())}")
        for i, s in enumerate(j["steps"], 1):
            out += ["", f"# ---- {job}, step {i}: {s.get('name') or s.get('id') or s.get('uses') or 'step'}"]
            if s.get("if"):
                out.append(f"# GitHub runs this step only when: {' '.join(str(s['if']).split())}")
            if "run" not in s:
                w = s.get("with") if isinstance(s.get("with"), dict) else {}
                out.append(f"# A GitHub step ({s.get('uses')}), nothing to run here."
                           + (f" It puts a copy of {w.get('ref') or w.get('repository') or 'main'} in the folder {w['path']}: make that folder yourself." if "checkout" in str(s.get("uses")) and w.get("path") else ""))
                continue
            left = writes_to_github(s["run"], pushers)
            if left:
                out += [f"# LEFT OUT: {left}."] + _comment(s["run"])
                continue
            body = [f"# left out (it would change your own git name): {line.strip()}" if re.match(r"\s*git config --global\b", line) else line
                    for line in fill(s["run"]).rstrip("\n").split("\n")]
            todo = unfilled("\n".join(body + _export(j.get("env")) + _export(s.get("env")) + [str(s.get("working-directory") or "")]))
            if todo:
                out.append(f"# FILL IN BY HAND before running (an earlier step's answer is in $GITHUB_OUTPUT): {'  '.join(todo)}")
            out += ["(", "set -e", 'cd "${GITHUB_WORKSPACE:?make the copy first}"', 'set -a; . "$GITHUB_ENV"; set +a'] + _export(j.get("env")) + _export(s.get("env"))
            if s.get("working-directory"):
                out.append(f'cd "{fill(s["working-directory"])}"')
            out += body + [")"]
    return "\n".join(out) + "\n"


def main(argv):
    known = harness.load()["workflows"]
    run = "--run" in argv
    names = [a if a.endswith(".yml") else f"{a}.yml" for a in argv if not a.startswith("--")]
    odd = [a for a in argv if a.startswith("--") and a != "--run"] + [n for n in names if n not in harness.workflow_files()]
    if odd or (run and len(names) != 1):
        print(f"run_local: {'I do not know ' + ', '.join(odd) if odd else '--run takes one workflow name'}. The workflows: {', '.join(harness.workflow_files())}", file=sys.stderr)
        return 2
    if run:
        print(script(names[0]), end="")
        return 0
    off = et_offset()
    shown = names or harness.workflow_files()
    print("DRY RUN. Nothing is run or sent.\n")
    for n in shown:
        print(describe(n, known.get(n, ["", ""])[1], off) + "\n")
    states = [harness.workflow_state(n) for n in shown]
    print(f"Times are Eastern {'winter' if off == 5 else 'summer'} time. The schedules are fixed in UTC, so they move an hour when the clocks change.")
    print(f"{len(shown)} workflows: {states.count('live')} on a schedule, {states.count('off')} switched off, {states.count('manual')} by hand, {states.count('ci')} for tests."
          + ("" if names else f" The folder .github/workflows has {len(harness.workflow_files())}."))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
