#!/usr/bin/env python3
"""mlb_tier_inputs.py -- THE TWELVE PREGAME INPUTS THE WHOLE-BOARD TIERS READ, built for every starting hitter of a slate day.

WHAT THIS IS (2026-12-19, Donovan: "make sure we're looking at the whole board ... building those gated systems and tier systems"). bots/mlb_tiers.py is
the rule (one voice with the site's lib/mlb/tiers.js); THIS file builds the numbers the rule reads: spot, o_hr, bl_hh, b_avg, b_k, p_k, p_h, p_gb,
opp_rapg, park_pre, m_hr, mix_real. It is a PORT of the deep dive's build.py (the site repo's claude/BASEBALL-DEEP-DIVE-2026-12-19.md: every starter in
all 2,430 games of 2026, 43,722 player-games). Where the site's lib/mlb/tiers.js header and build.py differ the header is the spec and the difference
is named below (there is one: see DIFFERENCES).

STRICTLY PREGAME. An input for a game on day D reads only games on days before D. A doubleheader's game 2 uses the SAME numbers as game 1 (the state is
advanced by whole days, never inside one). The state is advanced to D-1 before day D's inputs are read; asking for an input with `state.through >= D` is an
error, never a quiet read of the day's own games.

THE STATE IS INCREMENTAL (GitHub Actions has 25 minutes and no disk to spare). One small gzip JSON a season (state_<season>.json.gz, a few MB, public data, no
pick in it): a cold start (`seed`) replays the batted-ball files since 2024 once; every later day (`advance`) reads yesterday's batted-ball file and the day's box
scores and adds one day. It holds, per man, only what the inputs read:
  batter   all regular-season batted balls since 2024 [n, hr], the same by pitch type {type: [n, hr]}, this season [n, hard-hit], last season [n, hard-hit]
  pitcher  the last 250 pitch types he allowed to left- and right-side batters and to everyone, this season [n, ground balls], last season [n, ground balls]
  box      this season's batter [PA, AB, H, K] and pitcher [BF, H, K] lines, each team's [games, runs] and runs allowed, each venue's [games, home runs]
  priors   last season's player totals (statsapi) and league rates, the venue's last-season [games, HR]; frozen at seed
DIFFERENCES FROM build.py (every one named): (1) the opposing starter is the PROBABLE pitcher (the box score's first pitcher in the deep dive: a scratch is the one
place they differ); (2) a regular-season batted ball is one whose game_pk is on the regular-season schedule (gameType R, Final), not a hand-typed date window
(the window left out the 2024 Seoul and 2025 Tokyo series); (3) "this season" and "last season" are Y and Y-1 for any Y (the deep dive's were 2026 / 2025); the league
priors (.0454 HR, .4093 hard-hit, .4146 ground-ball, .2452 average, .2222 K) are recomputed from last season's data at seed, not typed; (4) where no real pitch
mix exists m_hr is None (build.py filled it from the league mix; the rule never reads it then, mix_real is false).
AN UNKNOWN IS None, NEVER 0: opp_rapg before the opponent has played 10 games, park_pre before 30 games (last season's count with this season's) at the venue, m_hr
with no real mix. bots/mlb_tiers.py never lets an unknown pass a part.

PROVED ON: a hand-computed TEST season (tests/test_mlb_tier_inputs.py) and one real 2026 replay compared with the deep dive's table (see the PR). NOT PROVED: a
live run (the offseason has none): the probable-pitcher / posted-lineup read, the box-score fetch on a real morning, runtime and the cache. NOT WIRED: no workflow
runs it yet; MLB_TIER_PICKS stays off (bots/mlb_dashboard.py build_team_lane_role_map).

CLI (run from the repo root):
    python3 bots/mlb_tier_inputs.py seed    --season 2027 --through 2027-04-01 --bbe-dir <dir of bbe_*.jsonl> --cache-dir <dir> --state <state.json.gz>
    python3 bots/mlb_tier_inputs.py advance --day 2027-04-02 --bbe-dir <dir> --cache-dir <dir> --state <state.json.gz>      # adds ONE day
    python3 bots/mlb_tier_inputs.py slate   --day 2027-04-03 --cache-dir <dir> --state <state.json.gz>                       # posted lineups -> inputs + tiers
"""
from __future__ import annotations

import argparse
import collections
import glob
import gzip
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

STATE_VERSION = 1
DECK = 250                 # the pitch-type window: his last 250 batted balls allowed
MIX_MIN = 40               # batted balls needed for a real pitch mix
OPP_MIN_GAMES = 10         # opp_rapg is unknown before this many games
PARK_MIN_GAMES = 30        # park_pre is unknown before this many games (last season's + this season's)
UA = "dash-network-bot/1.0 (mlb tier inputs)"
INPUT_KEYS = ("spot", "o_hr", "bl_hh", "b_avg", "b_k", "p_k", "p_h", "p_gb", "opp_rapg", "park_pre", "m_hr", "mix_real")


def shr(x: float, n: float, prior: float, k: float) -> float:
    """(x + k x prior) / (n + k): a rate pulled toward its prior by k pseudo-observations."""
    return (x + k * prior) / (n + k)


def _s(v) -> str:
    return str(int(v)) if isinstance(v, (int, float)) and float(v) == int(v) else str(v)


# ───────────────────────────── the state ─────────────────────────────

def new_state(season: int) -> Dict[str, Any]:
    return {
        "version": STATE_VERSION, "season": int(season), "through": None,
        "prior": {"ready": False, "lg": {}, "lgb": {}, "hit": {}, "pit": {}, "bat_prev": {}, "pit_prev": {}, "venue_prev": {}},
        "bat": {}, "pit": {}, "bx": {}, "px": {}, "tx": {}, "ta": {}, "vx": {}, "hands": {}, "teams": {}, "bbe_missing": [],
        "_prev_acc": {"lg": [0, 0, 0, 0], "game_hr": {}, "game_venue": {}},   # last season's league sums and per-game HR while seeding; folded into prior at finalize
    }


def _bat(st, pid):
    b = st["bat"].get(pid)
    if b is None:
        b = st["bat"][pid] = {"all": [0, 0], "pt": {}, "s": [0, 0]}
    return b


def _pit(st, pid):
    p = st["pit"].get(pid)
    if p is None:
        p = st["pit"][pid] = {"rs": {"L": [], "R": []}, "ra": [], "s": [0, 0]}
    return p


def apply_bbe(st: Dict[str, Any], rows: Iterable[dict], year: int, rs_pks: Optional[set]) -> int:
    """Add one day's batted balls (chronological within the day). A row counts only if its game is on the regular-season list `rs_pks`
    (None = every row counts: a caller that already filtered). year == season -> the season tables; season-1 -> last season's tables + league sums."""
    season, n_used = st["season"], 0
    acc = st["_prev_acc"]
    for r in rows:
        if rs_pks is not None and r.get("game_pk") not in rs_pks:
            continue
        bid, pid = _s(r["batter_id"]), _s(r["pitcher_id"])
        t = r.get("pitch_type") or "UN"
        hr, hh = int(bool(r.get("is_hr"))), int(bool(r.get("is_hard_hit")))
        gb = int(r.get("bb_type") == "ground_ball")
        b, p = _bat(st, bid), _pit(st, pid)
        b["all"][0] += 1
        b["all"][1] += hr
        a = b["pt"].setdefault(t, [0, 0])
        a[0] += 1
        a[1] += hr
        if t != "UN":
            if r.get("stand") in p["rs"]:
                p["rs"][r["stand"]].append(t)
            p["ra"].append(t)
        if year == season:
            b["s"][0] += 1
            b["s"][1] += hh
            p["s"][0] += 1
            p["s"][1] += gb
        elif year == season - 1:
            bp = st["prior"]["bat_prev"].setdefault(bid, [0, 0])
            bp[0] += 1
            bp[1] += hh
            pp = st["prior"]["pit_prev"].setdefault(pid, [0, 0])
            pp[0] += 1
            pp[1] += gb
            acc["lg"][0] += 1
            acc["lg"][1] += hr
            acc["lg"][2] += hh
            acc["lg"][3] += gb
            gk = _s(r["game_pk"])
            acc["game_hr"][gk] = acc["game_hr"].get(gk, 0) + hr
        n_used += 1
    return n_used


def trim_decks(st: Dict[str, Any]) -> None:
    for p in st["pit"].values():
        for k in ("L", "R"):
            if len(p["rs"][k]) > DECK:
                del p["rs"][k][:-DECK]
        if len(p["ra"]) > DECK:
            del p["ra"][:-DECK]


def finalize_prior(st: Dict[str, Any], hit_stats: Dict[str, dict], pit_stats: Dict[str, dict], prev_game_venue: Dict[str, int]) -> None:
    """Freeze last season's priors once its batted balls are in: league rates, each player's totals, and each venue's [games, home runs]."""
    acc = st["_prev_acc"]
    n, hr, hh, gb = acc["lg"]
    if n <= 0:
        raise ValueError("finalize_prior: no batted balls from last season were applied")
    lgb = {"hr": hr / n, "hh": hh / n, "gb": gb / n}
    H = collections.Counter()
    for s in hit_stats.values():
        for k in ("plateAppearances", "atBats", "hits", "strikeOuts"):
            H[k] += int(s.get(k, 0) or 0)
    P = collections.Counter()
    for s in pit_stats.values():
        for k in ("battersFaced", "hits", "strikeOuts"):
            P[k] += int(s.get(k, 0) or 0)
    lg = {"avg": H["hits"] / H["atBats"], "k": H["strikeOuts"] / H["plateAppearances"], "pk": P["strikeOuts"] / P["battersFaced"], "ph": P["hits"] / P["battersFaced"]}
    keep_h = ("plateAppearances", "atBats", "hits", "strikeOuts")
    keep_p = ("battersFaced", "hits", "strikeOuts")
    pr = st["prior"]
    pr["lg"], pr["lgb"] = lg, lgb
    pr["hit"] = {_s(k): {x: int(v.get(x, 0) or 0) for x in keep_h} for k, v in hit_stats.items()}
    pr["pit"] = {_s(k): {x: int(v.get(x, 0) or 0) for x in keep_p} for k, v in pit_stats.items()}
    vp: Dict[str, List[int]] = {}
    for gk, h in acc["game_hr"].items():
        v = prev_game_venue.get(gk)
        if v is None:
            continue
        a = vp.setdefault(_s(v), [0, 0])
        a[0] += 1
        a[1] += h
    pr["venue_prev"] = vp
    pr["ready"] = True
    acc["game_hr"], acc["lg"] = {}, [0, 0, 0, 0]


# ───────────────────────────── the box score ─────────────────────────────

def summarize_box(box: dict, meta: dict) -> dict:
    """One final game's box score reduced to what the state keeps. `meta` = {pk, date, venue, home, away} (ids). Port of build.py's box loop."""
    out = {"pk": meta["pk"], "date": meta["date"], "venue": meta["venue"], "teams": {}, "abbr": {}}
    for side in ("home", "away"):
        t = (box.get("teams") or {}).get(side) or {}
        tid = _s((t.get("team") or {}).get("id", meta.get(side)))
        out["abbr"][tid] = (t.get("team") or {}).get("abbreviation")
        bats, pits, runs, starter = [], [], 0, None
        pitchers = t.get("pitchers") or []
        if pitchers:
            starter = _s(pitchers[0])
        for pl in (t.get("players") or {}).values():
            pid = _s((pl.get("person") or {}).get("id"))
            st = pl.get("stats") or {}
            b = st.get("batting") or {}
            bo = pl.get("battingOrder")
            if b and (b.get("plateAppearances", 0) > 0 or bo):
                bo_i = int(bo) if bo else 0
                bats.append({"pid": pid, "bo": bo_i, "PA": b.get("plateAppearances", 0), "AB": b.get("atBats", 0), "H": b.get("hits", 0), "R": b.get("runs", 0),
                             "HR": b.get("homeRuns", 0), "K": b.get("strikeOuts", 0)})
                runs += b.get("runs", 0)
            pt = st.get("pitching") or {}
            if pt and pt.get("battersFaced", 0) > 0:
                pits.append({"pid": pid, "BF": pt.get("battersFaced", 0), "H": pt.get("hits", 0), "K": pt.get("strikeOuts", 0)})
        out["teams"][tid] = {"bats": bats, "pits": pits, "R": runs, "starter": starter}
    return out


def starters_of(summary: dict) -> List[dict]:
    """The starting hitters of a summarized box (battingOrder 100, 200 ... 900): [{pid, team, opp, spot, spid, venue, pk}]. Validation uses it."""
    ids = list(summary["teams"])
    out = []
    for tid, t in summary["teams"].items():
        opp = [x for x in ids if x != tid]
        oppt = summary["teams"].get(opp[0]) if opp else None
        for b in t["bats"]:
            if b["bo"] > 0 and b["bo"] % 100 == 0:
                out.append({"pid": b["pid"], "team": tid, "opp": opp[0] if opp else None, "spot": b["bo"] // 100, "spid": (oppt or {}).get("starter"),
                            "venue": _s(summary["venue"]), "pk": summary["pk"]})
    return out


def apply_box_day(st: Dict[str, Any], summaries: List[dict]) -> None:
    """Add one day's final box scores (batter and pitcher lines, team runs, venue home runs). Port of build.py's after-snapshot block."""
    for s in summaries:
        ids = list(s["teams"])
        for tid, abbr in s["abbr"].items():
            if abbr:
                st["teams"][abbr] = tid
        hr_game = 0
        for tid, t in s["teams"].items():
            for b in t["bats"]:
                x = st["bx"].setdefault(b["pid"], [0, 0, 0, 0])
                x[0] += b["PA"]
                x[1] += b["AB"]
                x[2] += b["H"]
                x[3] += b["K"]
                hr_game += b["HR"]
            for p in t["pits"]:
                x = st["px"].setdefault(p["pid"], [0, 0, 0])
                x[0] += p["BF"]
                x[1] += p["H"]
                x[2] += p["K"]
            g = st["tx"].setdefault(tid, [0, 0])
            g[0] += 1
            g[1] += t["R"]
            for o in ids:
                if o != tid:
                    a = st["ta"].setdefault(o, [0, 0])
                    a[0] += 1
                    a[1] += t["R"]
        v = st["vx"].setdefault(_s(s["venue"]), [0, 0])
        v[0] += 1
        v[1] += hr_game


def advance_day(st: Dict[str, Any], day: str, bbe_rows: Optional[Iterable[dict]], summaries: List[dict], rs_pks: Optional[set]) -> None:
    """Add ONE finished day. Days must come in order; a day already applied is a no-op (so a re-run is safe)."""
    if st["through"] is not None and day <= st["through"]:
        return
    if bbe_rows is None:
        st["bbe_missing"].append(day)
    else:
        apply_bbe(st, bbe_rows, int(day[:4]), rs_pks)
        trim_decks(st)
    apply_box_day(st, summaries)
    st["through"] = day


# ───────────────────────────── the inputs ─────────────────────────────

def _hit_prior(st, pid, num, den, min_den, lg):
    s = st["prior"]["hit"].get(pid)
    return s[num] / s[den] if s and s.get(den, 0) >= min_den else lg


def _pit_prior(st, pid, num, lg):
    s = st["prior"]["pit"].get(pid)
    return s[num] / s["battersFaced"] if s and s.get("battersFaced", 0) >= 150 else lg


def mix_of(st, pit_id: Optional[str], side: Optional[str]) -> Tuple[Dict[str, float], str]:
    """The starter's pitch-type mix to a batter's side: his last 250 to that side (40 needed), else his last 250 to everyone (40 needed), else none ('league')."""
    p = st["pit"].get(pit_id) if pit_id else None
    if not p:
        return {}, "league"
    dq = p["rs"].get(side) if side in ("L", "R") else None
    src = "side"
    if dq is None or len(dq) < MIX_MIN:
        dq, src = p["ra"], "all"
    if len(dq) < MIX_MIN:
        return {}, "league"
    dq = dq[-DECK:]
    c = collections.Counter(dq)
    tot = sum(c.values())
    return {k: v / tot for k, v in c.items()}, src


def hitter_inputs(st: Dict[str, Any], h: dict) -> Dict[str, Any]:
    """The twelve inputs for one starting hitter. h = {pid, team, opp, spot, spid, venue, bats, p_throws}; ids as strings or ints. Every input the state cannot
    support is None (never 0). Raises if the state has not been advanced to the day before (see hitter_inputs_on)."""
    pr = st["prior"]
    if not pr["ready"]:
        raise ValueError("the prior season is not frozen: run seed first")
    lg, lgb = pr["lg"], pr["lgb"]
    pid, spid = _s(h["pid"]), (_s(h["spid"]) if h.get("spid") not in (None, "") else None)
    team_opp = _s(h["opp"]) if h.get("opp") is not None else None
    venue = _s(h["venue"]) if h.get("venue") is not None else None
    out: Dict[str, Any] = {k: None for k in INPUT_KEYS}
    out["spot"] = int(h["spot"]) if h.get("spot") is not None else None
    b = st["bat"].get(pid) or {"all": [0, 0], "pt": {}, "s": [0, 0]}
    # power: all regular-season batted balls since 2024, pulled toward the league rate by 100
    o_hr = shr(b["all"][1], b["all"][0], lgb["hr"], 100)
    out["o_hr"] = o_hr
    # hard-hit: this season, pulled toward HIS last season with 100+ batted balls (else the league) by 60
    y = pr["bat_prev"].get(pid, [0, 0])
    out["bl_hh"] = shr(b["s"][1], b["s"][0], (y[1] / y[0]) if y[0] >= 100 else lgb["hh"], 60)
    # batter box rates
    x = st["bx"].get(pid, [0, 0, 0, 0])      # PA, AB, H, K
    out["b_avg"] = shr(x[2], x[1], _hit_prior(st, pid, "hits", "atBats", 150, lg["avg"]), 150)
    out["b_k"] = shr(x[3], x[0], _hit_prior(st, pid, "strikeOuts", "plateAppearances", 150, lg["k"]), 100)
    # the opposing starter
    if spid is not None:
        px = st["px"].get(spid, [0, 0, 0])   # BF, H, K
        out["p_k"] = shr(px[2], px[0], _pit_prior(st, spid, "strikeOuts", lg["pk"]), 150)
        out["p_h"] = shr(px[1], px[0], _pit_prior(st, spid, "hits", lg["ph"]), 150)
        ps = (st["pit"].get(spid) or {"s": [0, 0]})["s"]
        py = pr["pit_prev"].get(spid, [0, 0])
        out["p_gb"] = shr(ps[1], ps[0], (py[1] / py[0]) if py[0] >= 150 else lgb["gb"], 150)
    # the opposing team's runs allowed a game, the venue's home runs a game
    if team_opp is not None:
        ta = st["ta"].get(team_opp)
        out["opp_rapg"] = (ta[1] / ta[0]) if ta and ta[0] >= OPP_MIN_GAMES else None
    if venue is not None:
        v = st["vx"].get(venue, [0, 0])
        v0 = pr["venue_prev"].get(venue, [0, 0])
        games = v[0] + v0[0]
        out["park_pre"] = ((v[1] + v0[1]) / games) if games >= PARK_MIN_GAMES else None
    # the pitch-type matchup: his rate on each pitch type x the share of it the starter throws to his side
    bats, throws = h.get("bats"), h.get("p_throws")
    side = bats if bats in ("L", "R") else (("L" if throws == "R" else "R") if bats == "S" else None)
    mix, src = mix_of(st, spid, side)
    out["mix_real"] = src != "league"
    if out["mix_real"]:
        m = 0.0
        for t, w in mix.items():
            a = b["pt"].get(t, [0, 0])
            m += w * shr(a[1], a[0], o_hr, 50)
        out["m_hr"] = m
    return out


def hitter_inputs_on(st: Dict[str, Any], day: str, h: dict) -> Dict[str, Any]:
    """hitter_inputs for a game on `day`, refusing a state that is not exactly through the day before... or earlier (a stale state reads nothing of today)."""
    if st["through"] is None:
        raise ValueError("the state has no days yet")
    if st["through"] >= day:
        raise ValueError(f"the state is through {st['through']}: it already holds {day}'s games, which a pregame input may not read")
    return hitter_inputs(st, h)


# ───────────────────────────── reading files and the API ─────────────────────────────

def read_state(path: str) -> Dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        st = json.load(f)
    if st.get("version") != STATE_VERSION:
        raise ValueError(f"state version {st.get('version')} is not {STATE_VERSION}")
    return st


def write_state(st: Dict[str, Any], path: str) -> None:
    tmp = path + ".tmp"
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(st, f, separators=(",", ":"))
    os.replace(tmp, path)


def bbe_days(bbe_dir: str, start: str = "0000-00-00", end: str = "9999-99-99") -> Iterator[Tuple[str, List[dict]]]:
    """(day, rows) from bbe_<day>.jsonl files in date order. Rows are only the fields the state reads."""
    keep = ("game_pk", "batter_id", "pitcher_id", "stand", "pitch_type", "bb_type", "is_hr", "is_hard_hit")
    for f in sorted(glob.glob(os.path.join(bbe_dir, "bbe_????-??-??.jsonl"))):
        d = os.path.basename(f)[4:14]
        if not (start <= d <= end):
            continue
        rows = []
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if "batter_id" not in r or "pitcher_id" not in r or "game_pk" not in r:
                    continue
                rows.append({k: r.get(k) for k in keep})
        yield d, rows


def bbe_day(bbe_dir: str, day: str) -> Optional[List[dict]]:
    """One day's batted-ball rows, or None when the day's file is not there (the state says so: bbe_missing)."""
    if not os.path.exists(os.path.join(bbe_dir, f"bbe_{day}.jsonl")):
        return None
    for d, rows in bbe_days(bbe_dir, day, day):
        return rows
    return None


class Fetcher:
    """statsapi reads with a disk cache and a polite pace. Cache layout: <dir>/sched/<YYYY-MM>-01.json (a month's regular-season schedule), <dir>/box/<pk>.json,
    <dir>/prior/hit<Y>.json and pit<Y>.json. `sleep` seconds between live calls. A test passes `get` to read from memory."""

    def __init__(self, cache_dir: str, sleep: float = 0.2, get=None):
        self.dir, self.sleep, self._get, self._last = cache_dir, sleep, get, 0.0

    def _live(self, url: str):
        if self._get is not None:
            return self._get(url)
        import requests
        for i in range(4):
            w = self._last + self.sleep - time.time()
            if w > 0:
                time.sleep(w)
            self._last = time.time()
            try:
                r = requests.get(url, headers={"User-Agent": UA}, timeout=40)
                r.raise_for_status()
                return r.json()
            except Exception:
                time.sleep(1.5 * (i + 1))
        raise RuntimeError(f"unreadable: {url}")

    def cached(self, rel: str, url: str):
        p = os.path.join(self.dir, rel)
        if os.path.exists(p) and os.path.getsize(p) > 20:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        j = self._live(url)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(j, f)
        os.replace(p + ".tmp", p)
        return j

    def schedule_month(self, year: int, month: int) -> dict:
        a = date(year, month, 1)
        b = (date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1))
        return self.cached(f"sched/{a.isoformat()[:7]}-01.json",
                           f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&gameType=R&startDate={a}&endDate={b}&hydrate=probablePitcher,venue")

    def box(self, pk) -> dict:
        return self.cached(f"box/{pk}.json", f"https://statsapi.mlb.com/api/v1/game/{pk}/boxscore")

    def season_stats(self, year: int, group: str) -> dict:
        tag = "hit" if group == "hitting" else "pit"
        return self.cached(f"prior/{tag}{year}.json", f"https://statsapi.mlb.com/api/v1/stats?stats=season&group={group}&season={year}&playerPool=all&limit=2500&sportId=1&gameType=R")

    def people(self, ids: List[str]) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
        out = {}
        for i in range(0, len(ids), 100):
            j = self._live("https://statsapi.mlb.com/api/v1/people?personIds=" + ",".join(ids[i:i + 100]))
            for x in j.get("people", []):
                out[_s(x["id"])] = ((x.get("batSide") or {}).get("code"), (x.get("pitchHand") or {}).get("code"))
        return out


def season_games(fetch: Fetcher, year: int, through: Optional[str] = None, pending: Optional[List[Tuple[str, Any]]] = None) -> Dict[str, dict]:
    """{day: [games]} of the regular season's FINAL games, each {pk, date, venue, home, away, home_abbr, away_abbr}. Months before the season are empty.
    `pending`, when given, collects (day, pk) of games not final yet (not postponed, cancelled or suspended): a day with one is not a finished day."""
    by_pk: Dict[Any, dict] = {}
    last_month = int(through[5:7]) if through else 12
    for m in range(2, last_month + 1):
        j = fetch.schedule_month(year, m)
        for d in j.get("dates", []):
            for g in d.get("games", []):
                stt = g.get("status") or {}
                if pending is not None and g.get("gameType", "R") == "R" and stt.get("abstractGameState") != "Final" and stt.get("detailedState") not in ("Postponed", "Cancelled", "Suspended"):
                    pending.append((g.get("officialDate") or d.get("date"), g["gamePk"]))
                # a postponed game is listed (as "Final") on its ORIGINAL date too, under the same gamePk: only the one that was played counts
                if g.get("gameType", "R") != "R" or stt.get("abstractGameState") != "Final" or stt.get("detailedState") in ("Postponed", "Cancelled"):
                    continue
                day = g.get("officialDate") or d.get("date")
                if through and day > through:
                    continue
                t = g["teams"]
                by_pk[g["gamePk"]] = {
                    "pk": g["gamePk"], "date": day, "venue": (g.get("venue") or {}).get("id"), "home": t["home"]["team"]["id"], "away": t["away"]["team"]["id"],
                    "home_abbr": t["home"]["team"].get("abbreviation"), "away_abbr": t["away"]["team"].get("abbreviation")}
    by_day: Dict[str, List[dict]] = {}
    for g in by_pk.values():
        by_day.setdefault(g["date"], []).append(g)
    return by_day


def _daterange(a: str, b: str) -> Iterator[str]:
    d, e = date.fromisoformat(a), date.fromisoformat(b)
    while d <= e:
        yield d.isoformat()
        d += timedelta(days=1)


def seed(season: int, through: str, bbe_dir: str, fetch: Fetcher, first_year: int = 2024, log=print) -> Dict[str, Any]:
    """Cold start: replay every regular-season batted ball since `first_year`, freeze last season's priors, then add this season's days up to `through`
    (batted balls and box scores). One time, a few minutes; a daily run then only advances."""
    st = new_state(season)
    pks: Dict[int, set] = {}
    prev_venue: Dict[str, int] = {}
    for y in range(first_year, season):
        g = season_games(fetch, y)
        pks[y] = {x["pk"] for days in g.values() for x in days}
        if y == season - 1:
            prev_venue = {_s(x["pk"]): x["venue"] for days in g.values() for x in days}
    cur = season_games(fetch, season, through)
    pks[season] = {x["pk"] for days in cur.values() for x in days}
    last_hist = f"{season - 1}-12-31"
    for d, rows in bbe_days(bbe_dir, f"{first_year}-01-01", last_hist):
        apply_bbe(st, rows, int(d[:4]), pks.get(int(d[:4])))
        trim_decks(st)
    log(f"seed: history to {last_hist} read; {len(st['bat'])} batters, {len(st['pit'])} pitchers")
    finalize_prior(st, _splits(fetch.season_stats(season - 1, "hitting")), _splits(fetch.season_stats(season - 1, "pitching")), prev_venue)
    for day in sorted(cur):
        if day > through:
            break
        sums = [summarize_box(fetch.box(g["pk"]), g) for g in cur[day]]
        advance_day(st, day, bbe_day(bbe_dir, day), sums, pks[season])
    st["through"] = max(st["through"] or "", through)   # the days up to `through` without a game are off days: the state stands through them
    log(f"seed: through {st['through']}, {len(st['bx'])} hitters with box lines; bbe missing on {len(st['bbe_missing'])} days")
    return st


def _splits(j: dict) -> Dict[str, dict]:
    """One stat line a player from a statsapi season-stats read (a traded man's combined line, else the sum of his team lines)."""
    by: Dict[str, list] = collections.defaultdict(list)
    for s in (j.get("stats") or [{}])[0].get("splits", []):
        by[_s(s["player"]["id"])].append(s)
    out: Dict[str, dict] = {}
    for pid, l in by.items():
        if len(l) == 1:
            out[pid] = l[0]["stat"]
            continue
        comb = [s for s in l if "team" not in s or s.get("numTeams", 0) > 1]
        if comb:
            out[pid] = comb[0]["stat"]
        else:
            c: collections.Counter = collections.Counter()
            for s in l:
                for k, v in s["stat"].items():
                    if isinstance(v, int):
                        c[k] += v
            out[pid] = dict(c)
    return out


def advance_to(st: Dict[str, Any], day: str, bbe_dir: str, fetch: Fetcher, log=print) -> None:
    """Advance the state day by day up to and including `day` (one day on a normal morning; a gap is filled in order)."""
    first = (date.fromisoformat(st["through"]) + timedelta(days=1)).isoformat() if st["through"] else f"{st['season']}-03-01"
    if first > day:
        return
    pending: List[Tuple[str, Any]] = []
    games = season_games(fetch, st["season"], day, pending)
    if any(d <= day for d, _ in pending):
        raise ValueError(f"advance_to({day}): games on or before it are not final yet {[p for p in pending if p[0] <= day][:3]}: a day is added only once it is over")
    pks = {x["pk"] for days in games.values() for x in days}
    for d in _daterange(first, day):
        sums = [summarize_box(fetch.box(g["pk"]), g) for g in games.get(d, [])]
        rows = bbe_day(bbe_dir, d)
        if not sums and rows is None:
            st["through"] = d      # an off day: nothing to add, the day is still behind us
            continue
        advance_day(st, d, rows, sums, pks)
        log(f"advance: {d}: {len(sums)} games, bbe {'missing' if rows is None else len(rows)}")


def slate_hitters(fetch: Fetcher, day: str, st: Dict[str, Any]) -> List[dict]:
    """Tomorrow's starting hitters from the POSTED lineups and probable pitchers (statsapi schedule, hydrate lineups). A team with no posted lineup gives no
    hitters (the caller says so: nobody is guessed). Handedness is read once a man and kept in the state."""
    j = fetch._live(f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={day}&hydrate=lineups,probablePitcher,venue")
    hitters: List[dict] = []
    for d in j.get("dates", []):
        for g in d.get("games", []):
            if g.get("gameType") != "R":
                continue
            lu = g.get("lineups") or {}
            for side, other, key in (("home", "away", "homePlayers"), ("away", "home", "awayPlayers")):
                players = lu.get(key) or []
                if len(players) < 9:
                    continue
                t, o = g["teams"][side]["team"], g["teams"][other]["team"]
                sp = (g["teams"][other].get("probablePitcher") or {}).get("id")
                for i, p in enumerate(players[:9]):
                    hitters.append({"pid": _s(p["id"]), "name": p.get("fullName"), "team": _s(t["id"]), "team_abbr": t.get("abbreviation"), "opp": _s(o["id"]),
                                    "spot": i + 1, "spid": _s(sp) if sp else None, "venue": _s((g.get("venue") or {}).get("id")), "pk": g["gamePk"]})
    need = sorted({x["pid"] for x in hitters if x["pid"] not in st["hands"]} | {x["spid"] for x in hitters if x["spid"] and x["spid"] not in st["hands"]})
    if need:
        st["hands"].update({k: list(v) for k, v in fetch.people(need).items()})
    for x in hitters:
        x["bats"] = (st["hands"].get(x["pid"]) or [None, None])[0]
        x["p_throws"] = (st["hands"].get(x["spid"]) or [None, None])[1] if x["spid"] else None
    return hitters


def slate_games(fetch: Fetcher, day: str) -> Dict[int, dict]:
    """{game_pk: {venue, home, away, home_abbr, away_abbr, home_sp, away_sp}} for a day's regular-season games (ids as strings): what turns a board row
    (which knows only team abbreviations) into the ids the state is keyed on."""
    j = fetch._live(f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={day}&hydrate=probablePitcher,venue")
    out: Dict[int, dict] = {}
    for d in j.get("dates", []):
        for g in d.get("games", []):
            if g.get("gameType") != "R":
                continue
            t = g["teams"]
            out[g["gamePk"]] = {"venue": _s((g.get("venue") or {}).get("id")), "home": _s(t["home"]["team"]["id"]), "away": _s(t["away"]["team"]["id"]),
                                "home_abbr": t["home"]["team"].get("abbreviation"), "away_abbr": t["away"]["team"].get("abbreviation"),
                                "home_sp": _s((t["home"].get("probablePitcher") or {}).get("id")) if (t["home"].get("probablePitcher") or {}).get("id") else None,
                                "away_sp": _s((t["away"].get("probablePitcher") or {}).get("id")) if (t["away"].get("probablePitcher") or {}).get("id") else None}
    return out


def hitter_from_record(rec: Any, game: Optional[dict]) -> Optional[dict]:
    """A board row (bots/mlb_dashboard.py HitterRecord, or any object / dict with the same names) -> the hitter dict hitter_inputs reads. None when the row's
    club is on neither side of the game (an abbreviation we cannot place: that man has no tier, never a guess)."""
    def g(name, default=None):
        return rec.get(name, default) if isinstance(rec, dict) else getattr(rec, name, default)
    if not game:
        return None
    team = g("team")
    if team == game.get("home_abbr"):
        mine, opp, opp_sp = game["home"], game["away"], game.get("away_sp")
    elif team == game.get("away_abbr"):
        mine, opp, opp_sp = game["away"], game["home"], game.get("home_sp")
    else:
        return None
    pit = g("pitcher_id")
    spid = _s(pit) if pit not in (None, "", 0) else opp_sp          # the board's own probable starter first, else the schedule's
    spot = g("lineup_spot")
    return {"pid": _s(g("player_id")), "team": mine, "opp": opp, "spot": int(spot) if spot not in (None, "", 0) else None, "spid": spid,
            "venue": game["venue"], "bats": g("bats") or None, "p_throws": g("pitcher_throws") or None}


def slate_inputs(st: Dict[str, Any], day: str, hitters: List[dict]) -> List[dict]:
    """[{...hitter, inputs: {...}}] for a day, strictly pregame (the state must be through the day before)."""
    return [dict(h, inputs=hitter_inputs_on(st, day, h)) for h in hitters]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["seed", "advance", "slate"])
    ap.add_argument("--season", type=int)
    ap.add_argument("--through")
    ap.add_argument("--day")
    ap.add_argument("--bbe-dir", default="public/data/current/bbe_history")
    ap.add_argument("--cache-dir", default="public/data/current/mlb_tiers/cache")
    ap.add_argument("--state", required=True)
    a = ap.parse_args(argv)
    f = Fetcher(a.cache_dir)
    if a.cmd == "seed":
        if not (a.season and a.through):
            ap.error("seed needs --season and --through")
        write_state(seed(a.season, a.through, a.bbe_dir, f), a.state)
    elif a.cmd == "advance":
        if not a.day:
            ap.error("advance needs --day")
        st = read_state(a.state)
        advance_to(st, a.day, a.bbe_dir, f)
        write_state(st, a.state)
    else:
        if not a.day:
            ap.error("slate needs --day")
        st = read_state(a.state)
        import mlb_tiers
        hs = slate_inputs(st, a.day, slate_hitters(f, a.day, st))
        write_state(st, a.state)   # keeps the handedness cache
        for h in hs:
            print(json.dumps(dict(h, tiers=mlb_tiers.tiers_of(h["inputs"]))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
