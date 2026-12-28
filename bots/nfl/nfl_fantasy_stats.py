#!/usr/bin/env python3
"""nfl_fantasy_stats.py — the box scores FRANCHISE scores a week on.

WHY THIS EXISTS (2026-09-14). FRANCHISE scored every player ZERO for all of
Week 1. The site's lib/fantasy/nflFeed.js reads a per-player `game_stats`
block off the published slate and sync_nfl_week_feed writes it to
nfl_player_week_stats, where fantasy_points_for_stats() sums it -- and
nothing in this repo ever published that block. 535 players on the live
nfl_week.json, zero of them carrying a stat line. The whole downstream
pipeline (scheduler, sync, SQL scorer, matchup page) was working and summing
an empty object. Flagged in the site repo on 09-04 as the one piece of
football infrastructure blocking real scoring; never built.

WHY IT IS ITS OWN FILE AND ITS OWN WORKFLOW rather than a field on
nfl_week.json: the full NFL bot (nfl_bot.py) rebuilds the slate ~5 times on a
Sunday. A fantasy score that moves five times a day is not live scoring.
This script does one thing -- ESPN summary -> per-player fantasy stat line
-- takes seconds, needs only `requests`, and runs every 15 minutes in game
windows (.github/workflows/nfl-fantasy-stats.yml). The site merges it over
the slate on load.

OUTPUT: public/data/current/nfl_fantasy_stats.json

  {
    "season": 2026, "week": 1, "built_at": "...",
    "games":   [{game_id, week, state, completed, home, away,
                 home_score, away_score, kickoff}],
    "players": {"<gsis_id>": {passing_yards, passing_touchdowns,
                 interceptions, rushing_yards, rushing_touchdowns,
                 receptions, receiving_yards, receiving_touchdowns,
                 fumbles_lost, two_point_conversions, extra_points,
                 field_goals_0_39, field_goals_40_49, field_goals_50_plus,
                 return_touchdowns}},
    "defense": {"<TEAM>": {points_allowed, def_sacks, def_interceptions,
                 def_fumble_recoveries, def_touchdowns, def_safeties}}
  }

The player keys are exactly the canonical names in the site's
normalizeStats() / fantasy_points_for_stats(), so nothing is remapped
downstream. Only games that are LIVE or FINAL contribute a line: a game that
has not kicked off has no box score and its players are simply absent, which
the site already renders as "no points yet" rather than 0.

JOIN. ESPN keys athletes by its own id; FRANCHISE keys players by gsis id.
The published nfl_week.json already carries `espn_id` on 533 of 535 rows
(nfl_injuries.attach_espn_ids), so the crosswalk is read straight off the
slate this run is scoring -- no nflreadpy download, no second source of
truth. An ESPN line with no match is dropped and COUNTED in the log, never
name-matched.

THE ROSTER IDS (2026-12-24). The slate lists only the men the model rates, so
a fullback, a backup or a man ruled out of the slate who still played had a
box-score line and no id to join it to, and the line was dropped. From week 16
of 2026 on (ROSTER_IDS_FROM) the ids in the published nfl_roster.json (every
active, reserve and practice-squad player) fill the gaps. The slate's own id
always wins. An EARLIER week never reads the roster: a week already published
keeps the lines it has. No roster file -> slate ids only, and the log says so.

WHAT IS PARSED BY KEY, NEVER BY INDEX. ESPN ships `keys` beside `labels` per
category ("passingYards", "rushingTouchdowns", ...). A fixed column offset
would silently start reading yards-per-carry as yards when ESPN adds a
column; a missing key is a loud 0 in the log instead.

FIELD GOALS BY DISTANCE come from `scoringPlays` text ("Jake Bates 51 Yd
Field Goal"), not the box score (which only has made/att). A made FG whose
distance line could not be found is counted in the 0-39 bucket -- the
LOWEST tier, 3 points -- so a kicker is never over-credited and never loses
a kick that the box score says he made. The log says when this happens.

TWO-POINT CONVERSIONS are also only in scoringPlays text: "(Bucky Irving
Run for Two-Point Conversion)" / "(Deshaun Watson Pass to Denzel Boston for
Two-Point Conversion)". A run credits the runner; a pass credits the passer
AND the receiver, +1 each (standard scoring: the site's one 2-pt term is 2
points to every player who threw, ran or caught a successful conversion).
Until 2026-11-29 the parser read only the first name in the parentheses, so a
2-pt pass credited the passer and never the receiver.

D/ST: sacks and INTs from the defensive/interceptions categories summed per
team; fumble recoveries are the OPPONENT's fumbles_lost (a lost fumble is by
definition recovered by the other side -- ESPN's own `fumblesRecovered`
column mixes own and opponent recoveries); defensive and special-teams TDs
and safeties from scoringPlays; points_allowed is the opponent's score.

A FUMBLE TOUCHDOWN IS A D/ST SCORE ONLY WHEN THE DEFENSE RECOVERED. ESPN
writes "James Mitchell 0 Yd Fumble Recovery" for a tight end falling on his
own team's fumble in the end zone exactly as it writes "T.J. Watt Fumble
Recovery in End Zone", and until 2026-11-29 both were a D/ST touchdown for
the scoring team (DAL, 2026 week 8). The words cannot tell them apart; the
team ids can: the scoring play's `team.id` is the side that recovered, and
the same play in `drives` carries `start.team.id`, the side that had the ball
at the snap. Recovered by the side that had the ball on a 1st-3rd down
scrimmage play -> the offense kept it -> no D/ST touchdown (the player's TD
is whatever ESPN's box score gives him; this file adds nothing). Recovered by
the other side -> D/ST touchdown. A 4th-down or no-down play (punt, kickoff:
a muff recovered by the kicking team IS a special-teams score) or a play not
found in `drives` keeps the D/ST credit and says so in the log.

Never invents a number: anything ESPN did not say is absent or 0 with a
log line, never estimated.

THE WEEK FILE (2026-11-15): nfl_fantasy_stats_<season>_wNN.json. FRANCHISE
weeks 4, 5, 6, 8 and 9 never finished: the Monday night game went final after
this job's last run, the slate rolled to the next week on Tuesday, and the
site (which only merges a stats file whose week IS the slate's) could never
reach the old week again -- every Monday player scored 0 and five weeks of
standings stayed open until they were repaired by hand. So every run now also
writes the week it scored to its OWN file, and that file only ever GAINS:

  * it is merged over the copy already published (a line joined on Sunday,
    while that team was still on the slate, is never lost to a later run
    whose slate has moved on -- a club on bye next week is not on next
    week's slate, so its espn ids would no longer join);
  * it carries the espn -> gsis ids it has seen (`xw`), for the same reason;
  * it says which game each line belongs to (`player_game`), so the site can
    close ONE stranded game without touching the rest of the week;
  * `closed` is true once every game of the week is final.

And once ESPN has moved on to the next week, a run first finishes LAST week's
file if it is not closed. The site's scoring cron reads the week file for any
week it still has open (lib/fantasy/strandedWeeks.js).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

import requests

import nfl_espn

SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # bots/sealed_data.py
import sealed_data  # noqa: E402

WEEK_JSON = ("https://raw.githubusercontent.com/donthebuilder/"
             "dash-network-bot/data/public/data/current/nfl_week.json")
ROSTER_JSON = ("https://raw.githubusercontent.com/donthebuilder/"
               "dash-network-bot/data/public/data/current/nfl_roster.json")
# (season, week): the first week that also joins on the roster's ids. Never move it back: it would change published weeks.
ROSTER_IDS_FROM = (2026, 16)
WEEK_FILE = "nfl_fantasy_stats_{season}_w{week:02d}.json"
WEEK_URL = ("https://raw.githubusercontent.com/donthebuilder/"
            "dash-network-bot/data/public/data/current/" + WEEK_FILE)
TIMEOUT = 30

PLAYER_KEYS = ("passing_yards", "passing_touchdowns", "interceptions",
               "rushing_yards", "rushing_touchdowns", "receptions",
               "receiving_yards", "receiving_touchdowns", "fumbles_lost",
               "two_point_conversions", "extra_points", "field_goals_0_39",
               "field_goals_40_49", "field_goals_50_plus", "return_touchdowns")

# ESPN category -> {ESPN key: our key}. Parsed by KEY (see module doc).
_WANT: dict[str, dict[str, str]] = {
    "passing":   {"passingYards": "passing_yards",
                  "passingTouchdowns": "passing_touchdowns",
                  "interceptions": "interceptions"},
    "rushing":   {"rushingYards": "rushing_yards",
                  "rushingTouchdowns": "rushing_touchdowns"},
    "receiving": {"receptions": "receptions",
                  "receivingYards": "receiving_yards",
                  "receivingTouchdowns": "receiving_touchdowns"},
    "fumbles":   {"fumblesLost": "fumbles_lost"},
    "kicking":   {"fieldGoalsMade/fieldGoalAttempts": "_fg_made",
                  "extraPointsMade/extraPointAttempts": "extra_points"},
    "kickreturns": {"kickReturnTouchdowns": "return_touchdowns"},
    "puntreturns": {"puntReturnTouchdowns": "return_touchdowns"},
}
_DEF_WANT: dict[str, dict[str, str]] = {
    "defensive":     {"sacks": "def_sacks"},
    "interceptions": {"interceptions": "def_interceptions"},
}

_FG_RE = re.compile(r"^(?P<name>.+?)\s+(?P<yds>\d+)\s+Yd\s+Field\s+Goal", re.I)
# "(Passer Pass to Receiver for Two-Point Conversion)" -- what ESPN writes (every 2026 2-pt pass) --
# and the older "(Receiver Pass From Passer for Two-Point Conversion)". Both men are credited.
_TWO_PT_PASS_RE = re.compile(r"\((?P<a>[^()]+?)\s+Pass\s+(?:to|from)\s+(?P<b>[^()]+?)\s+for\s+Two-Point\s+Conversion\)", re.I)
_TWO_PT_RUN_RE = re.compile(r"\((?P<name>[^()]+?)\s+(?:Run|Rush)\s+for\s+Two-Point\s+Conversion\)", re.I)
_DEF_TD_RE = re.compile(r"(Interception|Fumble|Blocked|Punt|Kickoff|Kick)\s+(Return|Recovery)", re.I)
_FUMBLE_TD_RE = re.compile(r"\bFumble\s+(Return|Recovery)\b", re.I)


def _snaps(summary: dict) -> dict[str, tuple[str, int | None]]:
    """play id -> (team id with the ball at the snap, down) off `drives`."""
    drives = summary.get("drives") or {}
    blocks = list(drives.get("previous") or [])
    if isinstance(drives.get("current"), dict):
        blocks.append(drives["current"])
    out: dict[str, tuple[str, int | None]] = {}
    for d in blocks:
        for pl in (d.get("plays") or []):
            start = pl.get("start") or {}
            tid = str(((start.get("team") or {}).get("id")) or "")
            if pl.get("id") is not None and tid:
                down = start.get("down")
                out[str(pl["id"])] = (tid, down if isinstance(down, int) else None)
    return out


def _defense_recovered(play: dict, snaps: dict[str, tuple[str, int | None]]) -> tuple[bool, str | None]:
    """(is a D/ST touchdown, log note) for a fumble TD. See the module doc."""
    scorer = str(((play.get("team") or {}).get("id")) or "")
    snap = snaps.get(str(play.get("id")))
    text = str(play.get("text") or "")
    if not scorer or not snap:
        return True, f"fumble TD with no possession data -- kept as D/ST: {text!r}"
    had_ball, down = snap
    if had_ball != scorer:
        return True, None
    if down in (1, 2, 3):
        return False, f"offense recovered its own fumble for the TD -- not a D/ST touchdown: {text!r}"
    return True, f"fumble TD by the side that had the ball on a down-{down} play (kick?) -- kept as D/ST: {text!r}"


def _num(v: Any) -> float:
    try:
        return float(str(v).strip())
    except Exception:
        return 0.0


def _made(v: Any) -> float:
    """ESPN publishes kicking as MADE/ATT ("2/3"). Only made counts."""
    s = str(v or "")
    return _num(s.split("/")[0]) if "/" in s else _num(s)


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower().replace("jr", "").replace("sr", "").replace("iii", "").replace("ii", ""))


def fetch_summary(game_id: str) -> dict:
    try:
        r = requests.get(SUMMARY, params={"event": game_id}, timeout=TIMEOUT)
        if not r.ok:
            return {}
        return r.json() or {}
    except Exception:
        return {}


def parse_game(summary: dict, home: str, away: str, home_score: int, away_score: int) -> tuple[dict[str, dict], dict[str, dict], list[str]]:
    """(players_by_espn_id, defense_by_team, notes) for one game.

    Pure: takes the summary dict, never fetches. Tested against a real
    completed Week 1 summary in tests/test_nfl_fantasy_stats.py.
    """
    notes: list[str] = []
    players: dict[str, dict] = {}
    # (team, normalized name) -> espn id, for the scoringPlays joins.
    by_name: dict[tuple[str, str], str] = {}
    defense: dict[str, dict] = {
        home: {"points_allowed": int(away_score), "def_sacks": 0.0, "def_interceptions": 0.0,
               "def_fumble_recoveries": 0.0, "def_touchdowns": 0.0, "def_safeties": 0.0},
        away: {"points_allowed": int(home_score), "def_sacks": 0.0, "def_interceptions": 0.0,
               "def_fumble_recoveries": 0.0, "def_touchdowns": 0.0, "def_safeties": 0.0},
    }
    fumbles_lost_by_team: dict[str, float] = {home: 0.0, away: 0.0}
    fg_made_by_id: dict[str, float] = {}

    for team_blk in ((summary.get("boxscore") or {}).get("players") or []):
        team = nfl_espn._abbr(((team_blk.get("team") or {}).get("abbreviation")) or "")
        for cat in (team_blk.get("statistics") or []):
            cname = str(cat.get("name") or "").lower()
            keys = [str(k) for k in (cat.get("keys") or [])]
            idx = {k: i for i, k in enumerate(keys)}
            want = _WANT.get(cname)
            dwant = _DEF_WANT.get(cname)
            if not want and not dwant:
                continue
            for a in (cat.get("athletes") or []):
                ath = a.get("athlete") or {}
                eid = str(ath.get("id") or "")
                if not eid:
                    continue
                stats = a.get("stats") or []
                if want:
                    row = players.setdefault(eid, {"_team": team, "_name": ath.get("displayName") or "",
                                                   **{k: 0.0 for k in PLAYER_KEYS}})
                    by_name[(team, _norm_name(ath.get("displayName") or ""))] = eid
                    for ek, col in want.items():
                        i = idx.get(ek)
                        if i is None or i >= len(stats):
                            notes.append(f"{team} {cname}: key {ek} missing from ESPN")
                            continue
                        if col == "_fg_made":
                            fg_made_by_id[eid] = _made(stats[i])
                        elif col == "extra_points":
                            row[col] = _made(stats[i])
                        else:
                            # A man can appear in two categories; the keys are
                            # disjoint per category, so plain assignment is
                            # right -- except return TDs, which come from two
                            # categories and SUM.
                            if col == "return_touchdowns":
                                row[col] += _num(stats[i])
                            else:
                                row[col] = _num(stats[i])
                    if cname == "fumbles":
                        i = idx.get("fumblesLost")
                        if i is not None and i < len(stats):
                            fumbles_lost_by_team[team] = fumbles_lost_by_team.get(team, 0.0) + _num(stats[i])
                if dwant and team in defense:
                    for ek, col in dwant.items():
                        i = idx.get(ek)
                        if i is None or i >= len(stats):
                            continue
                        defense[team][col] += _num(stats[i])

    # A lost fumble is the other side's recovery.
    if home in defense:
        defense[home]["def_fumble_recoveries"] = fumbles_lost_by_team.get(away, 0.0)
    if away in defense:
        defense[away]["def_fumble_recoveries"] = fumbles_lost_by_team.get(home, 0.0)

    # scoringPlays: FG distances, two-point conversions, defensive TDs, safeties.
    fg_seen: dict[str, float] = {}
    snaps = _snaps(summary)
    for p in (summary.get("scoringPlays") or []):
        text = str(p.get("text") or "")
        team = nfl_espn._abbr(((p.get("team") or {}).get("abbreviation")) or "")
        stype = str((p.get("scoringType") or {}).get("displayName") or "").lower()
        if stype == "field goal":
            m = _FG_RE.match(text)
            if not m:
                notes.append(f"FG text not parsed: {text!r}")
                continue
            eid = by_name.get((team, _norm_name(m.group("name"))))
            if not eid:
                notes.append(f"FG kicker not in box: {text!r}")
                continue
            yds = int(m.group("yds"))
            col = "field_goals_0_39" if yds <= 39 else "field_goals_40_49" if yds <= 49 else "field_goals_50_plus"
            players[eid][col] += 1
            fg_seen[eid] = fg_seen.get(eid, 0.0) + 1
        elif stype == "safety":
            if team in defense:
                defense[team]["def_safeties"] += 1
        elif stype == "touchdown":
            if _DEF_TD_RE.search(text) and team in defense:
                is_dst, note = (_defense_recovered(p, snaps) if _FUMBLE_TD_RE.search(text) else (True, None))
                if note:
                    notes.append(note)
                if is_dst:
                    defense[team]["def_touchdowns"] += 1
            mp = _TWO_PT_PASS_RE.search(text)
            mr = None if mp else _TWO_PT_RUN_RE.search(text)
            names = [mp.group("a"), mp.group("b")] if mp else [mr.group("name")] if mr else []
            for nm in names:
                eid = by_name.get((team, _norm_name(nm)))
                if eid:
                    players[eid]["two_point_conversions"] += 1
                else:
                    notes.append(f"2-pt player {nm!r} not in box: {text!r}")

    # Reconcile FG counts: the box score's made total is the source of truth
    # for HOW MANY; scoringPlays only tells us how far. Unplaced kicks land
    # in the lowest tier, never dropped, never promoted.
    for eid, made in fg_made_by_id.items():
        placed = fg_seen.get(eid, 0.0)
        if made > placed:
            players[eid]["field_goals_0_39"] += made - placed
            notes.append(f"{players[eid]['_name']}: {int(made - placed)} FG without a distance line -> 0-39 tier")
        elif placed > made:
            notes.append(f"{players[eid]['_name']}: scoringPlays has {int(placed)} FG, box says {int(made)} -- keeping the plays")

    return players, defense, notes


def _slate_crosswalk(week_json: dict) -> tuple[dict[str, str], int, int]:
    """(espn_id -> gsis player_id, season, week) off the published slate."""
    xw: dict[str, str] = {}
    for p in (week_json.get("players") or []):
        e, g = str(p.get("espn_id") or ""), str(p.get("player_id") or "")
        if e and g:
            xw[e] = g
    return xw, int(week_json.get("season") or 0), int(week_json.get("week") or 0)


def _roster_crosswalk(roster_json: dict | None) -> dict[str, str]:
    """espn_id -> gsis_id off the published nfl_roster.json."""
    out: dict[str, str] = {}
    for p in ((roster_json or {}).get("players") or []):
        e, g = str(p.get("espn_id") or ""), str(p.get("gsis_id") or "")
        if e and g:
            out[e] = g
    return out


def fetch_roster() -> dict | None:
    """The roster as published, or None. A missing roster never fails the run: the slate's ids still join."""
    try:
        r = sealed_data.requests_get(ROSTER_JSON, timeout=TIMEOUT)
        r.raise_for_status()
        j = r.json()
        return j if isinstance(j, dict) else None
    except Exception as exc:
        print(f"  roster unavailable ({type(exc).__name__}: {exc}); joining on the slate's ids only")
        return None


def build(week_json: dict, year: int, week_override: int | None = None,
          extra_xw: dict[str, str] | None = None, roster_json: dict | None = None) -> dict:
    xw, slate_season, slate_week = _slate_crosswalk(week_json)
    # ids an earlier run of this week already joined (the week file's `xw`); the slate's own id wins
    xw = {**(extra_xw or {}), **xw}
    week = week_override or nfl_espn.current_week(year) or slate_week
    season = year or slate_season
    # The playoffs are another list on ESPN with its own count (2026-12-28): asked for "regular season, week 19" it answers no games, and
    # the box scores stopped at Week 18. slice_for maps our 19-22 onto it; a game whose clubs are not known yet is not a game to score.
    seasontype, espn_week = nfl_espn.slice_for(week)
    games = nfl_espn.named_games(nfl_espn.fetch(seasontype=seasontype, week=espn_week, year=season))
    print(f"  season {season} week {week}: {len(games)} game(s) on ESPN, {len(xw)} slate ids to join")
    # the roster only fills gaps: a man the slate already has an id for keeps it, and a week before the start is untouched
    known = set(xw.values())
    roster_xw = ({e: g for e, g in _roster_crosswalk(roster_json).items() if e not in xw and g not in known}
                 if (season, week) >= ROSTER_IDS_FROM else {})

    out_games, players_out, defense_out = [], {}, {}
    player_game: dict[str, str] = {}
    joined = off_slate = unjoined = 0
    for g in games:
        state = g.get("state")
        out_games.append({k: g.get(k) for k in ("game_id", "week", "kickoff", "home", "away",
                                                 "home_score", "away_score", "state", "completed")})
        if state not in ("in", "post"):
            continue
        summary = fetch_summary(g["game_id"])
        if not summary:
            print(f"  {g['away']}@{g['home']}: summary unavailable -- no line this run")
            continue
        players, defense, notes = parse_game(summary, g["home"], g["away"],
                                             int(g.get("home_score") or 0), int(g.get("away_score") or 0))
        for team, line in defense.items():
            defense_out[team] = {k: (int(v) if k == "points_allowed" else v) for k, v in line.items()}
        for eid, row in players.items():
            gsis = xw.get(eid)
            if not gsis and eid in roster_xw:
                # kept in `xw`, so a man released before a later run of this week still joins
                gsis = xw[eid] = roster_xw[eid]
                off_slate += 1
            if not gsis:
                unjoined += 1
                print(f"    no id for {row['_name']} ({row['_team']}, ESPN {eid}) -- line dropped")
                continue
            joined += 1
            players_out[gsis] = {k: row[k] for k in PLAYER_KEYS}
            player_game[gsis] = str(g["game_id"])
        for n in notes[:8]:
            print(f"    note {g['away']}@{g['home']}: {n}")
        print(f"  {g['away']}@{g['home']} [{state}] {len(players)} lines")
    print(f"  joined {joined} line(s), {off_slate} of them by a roster id; {unjoined} ESPN line(s) had no match (dropped, not name-matched)")
    return {
        "season": season, "week": week,
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source": "espn",
        "games": out_games,
        "players": players_out,
        "defense": defense_out,
        "player_game": player_game,
        "xw": xw,
        "counts": {"games": len(out_games), "scored_games": sum(1 for g in out_games if g["state"] in ("in", "post")),
                   "players": len(players_out), "unjoined": unjoined},
    }


def _done(g: dict) -> bool:
    return bool(g.get("completed")) or str(g.get("state") or "") == "post"


def merge_week(old: dict | None, new: dict) -> dict:
    """The week file: `new` laid over the copy already published. It only gains.

    Games come from the newer build (ESPN's own state), except that a game the
    old copy has as final is never taken back to not-final. A player line, a
    defence line, a line's game and an id already in the old copy stay unless
    the new build has its own. A copy from another season or week is ignored.
    """
    same = bool(old) and int(old.get("season") or 0) == int(new["season"]) and int(old.get("week") or 0) == int(new["week"])
    o = old if same else {}
    old_games = {str(g.get("game_id")): g for g in (o.get("games") or [])}
    games = []
    for g in new["games"]:
        was = old_games.get(str(g.get("game_id")))
        games.append(was if (was and _done(was) and not _done(g)) else g)
    seen = {str(g.get("game_id")) for g in games}
    games += [g for gid, g in old_games.items() if gid not in seen]
    out = {
        "season": new["season"], "week": new["week"], "built_at": new["built_at"], "source": new.get("source", "espn"),
        "games": games,
        "players": {**(o.get("players") or {}), **new["players"]},
        "defense": {**(o.get("defense") or {}), **new["defense"]},
        "player_game": {**(o.get("player_game") or {}), **(new.get("player_game") or {})},
        "xw": {**(o.get("xw") or {}), **(new.get("xw") or {})},
    }
    out["closed"] = bool(games) and all(_done(g) for g in games)
    out["counts"] = {"games": len(games), "final_games": sum(1 for g in games if _done(g)), "players": len(out["players"])}
    return out


def fetch_week_file(season: int, week: int) -> dict | None:
    """The week file as published, or None (never published, unreachable, unreadable)."""
    try:
        r = requests.get(WEEK_URL.format(season=season, week=week), timeout=TIMEOUT)
        if r.status_code != 200:
            return None
        j = r.json()
        return j if isinstance(j, dict) else None
    except Exception:
        return None


def write_week_file(out: Path, payload: dict, published: dict | None) -> dict:
    merged = merge_week(published, payload)
    name = WEEK_FILE.format(season=merged["season"], week=merged["week"])
    (out / name).write_text(json.dumps(merged, separators=(",", ":")))
    print(f"wrote {out / name}: {merged['counts']} closed={merged['closed']}")
    return merged


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=nfl_espn.season_of())
    ap.add_argument("--week", type=int, default=None)
    ap.add_argument("--out", default="public/data/current")
    ap.add_argument("--slate", default=None, help="local nfl_week.json instead of the data branch")
    ap.add_argument("--roster", default=None, help="local nfl_roster.json instead of the data branch")
    a = ap.parse_args()

    if a.slate:
        week_json = json.loads(Path(a.slate).read_text())
    else:
        try:
            r = sealed_data.requests_get(WEEK_JSON, timeout=TIMEOUT)   # nfl_week.json is published sealed
            r.raise_for_status()
            week_json = r.json()
        except Exception as exc:
            print(f"slate unavailable ({type(exc).__name__}: {exc}); nothing to join against")
            return 1
    week = a.week or nfl_espn.current_week(a.season) or int(week_json.get("week") or 0)
    published = fetch_week_file(a.season, week) if week else None
    roster = json.loads(Path(a.roster).read_text()) if a.roster else fetch_roster()
    payload = build(week_json, a.season, week or None, extra_xw=(published or {}).get("xw"), roster_json=roster)
    if not payload["games"]:
        print("no games from ESPN -- refusing to publish an empty file over a good one")
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    # the live file is what it always was: the two week-file keys stay out of it
    live = {k: v for k, v in payload.items() if k not in ("xw", "player_game")}
    (out / "nfl_fantasy_stats.json").write_text(json.dumps(live, separators=(",", ":")))
    print(f"wrote {out / 'nfl_fantasy_stats.json'}: {payload['counts']}")
    write_week_file(out, payload, published)
    # LAST WEEK, IF IT NEVER CLOSED. Only on a scheduled run (no --week), only once ESPN is on a later week, and
    # only until that file says closed -- one extra pass a week in the usual case. A failure here never fails the run.
    if not a.week and payload["week"] > 1:
        try:
            last = payload["week"] - 1
            prev = fetch_week_file(a.season, last)
            if not (prev and prev.get("closed")):
                print(f"week {last} is not closed in its week file -- finishing it")
                back = build(week_json, a.season, last, extra_xw=(prev or {}).get("xw"), roster_json=roster)
                if back["games"]:
                    write_week_file(out, back, prev)
        except Exception as exc:
            print(f"  last week's file could not be finished ({type(exc).__name__}: {exc}); the next run tries again")
    return 0


if __name__ == "__main__":
    sys.exit(main())
