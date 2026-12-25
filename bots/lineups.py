"""
lineups.py -- who is actually in the game tonight, and the lines that go with it.

    python bots/lineups.py mlb|nhl|nba|nfl [YYYY-MM-DD]

Per sport, what the public feeds really give us:
  MLB  posted batting orders (statsapi), with the spot, and the probable starters.
  NHL  ESPN's probable starting goalie per team (it is a probable, not a confirmation).
  NBA  ESPN's starting five once it is in, close to tip (Confirmed); before that our own estimate from
       the last five games and the injury report (Expected). nba_starters() below.
  NFL  no pregame inactives feed we can reach; same.
  All  start time, status, and the book's spread / total where ESPN carries it (the input the
       pregame forecast will use).

CHANCE HE STARTS (MLB, measured on 7,557 graded board players, 2026):
    lineup posted and he is in it   plays 98%  (2.0% never came to the plate)
    lineup NOT posted at lock       plays 76%  (23.9% never came to the plate, n=213)
    lineup posted and he is not in it   0%
apply_mlb() multiplies these into p_play so an unposted bat is discounted instead of trusted.

LOCK LATER: lock_decision() says WAIT while a lineup is still unposted and first pitch is more than
LOCK_FLOOR_MIN away, LOCK once it is posted, and LOCK_UNCONFIRMED at the floor (flagged, with the
76% already in the number). pick_lock.py still freezes at first pitch; this is the rule it would call.
"""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

P_IN_LINEUP = 0.98
P_UNPOSTED = 0.76
P_NOT_IN_POSTED = 0.0
LOCK_FLOOR_MIN = 20

MLB = "https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={d}&hydrate=lineups,probablePitcher,team"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/{}/scoreboard?dates={}"
LEAGUE = {"nhl": "hockey/nhl", "nba": "basketball/nba", "nfl": "football/nfl", "mlb": "baseball/mlb"}


def _get(url: str) -> Dict[str, Any]:
    raw = subprocess.run(["curl", "-s", "-m", "30", url], capture_output=True, text=True).stdout
    return json.loads(raw)


def mlb(day: str) -> List[Dict[str, Any]]:
    out = []
    for dte in _get(MLB.format(d=day)).get("dates", []):
        for g in dte.get("games", []):
            lu = g.get("lineups") or {}
            sides = {}
            for side, key in (("away", "awayPlayers"), ("home", "homePlayers")):
                team = g["teams"][side]["team"]
                players = lu.get(key) or []
                sides[side] = {"team": team.get("abbreviation") or team.get("name"), "posted": len(players) >= 9,
                               "order": {str(p["id"]): i + 1 for i, p in enumerate(players)},
                               "probable": (g["teams"][side].get("probablePitcher") or {}).get("fullName")}
            out.append({"sport": "mlb", "game_id": g["gamePk"], "start_utc": g.get("gameDate"),
                        "status": g["status"]["detailedState"], "sides": sides,
                        "lineup_posted": all(s["posted"] for s in sides.values())})
    return out


def espn(sport: str, day: str) -> List[Dict[str, Any]]:
    out = []
    for e in _get(ESPN.format(LEAGUE[sport], day.replace("-", ""))).get("events", []):
        c = e["competitions"][0]
        odds = (c.get("odds") or [{}])[0]
        sides = {}
        for x in c["competitors"]:
            pr = x.get("probables") or []
            sides[x["homeAway"]] = {"team": x["team"]["abbreviation"],
                                    "probable_goalie": next((p["athlete"]["displayName"] for p in pr
                                                             if p.get("name") == "probableStartingGoalie"), None)}
        out.append({"sport": sport, "game_id": e["id"], "start_utc": e.get("date"),
                    "status": e["status"]["type"]["description"], "sides": sides, "lineup_posted": False,
                    "spread": odds.get("details"), "total": odds.get("overUnder")})
    return out


def fetch(sport: str, day: Optional[str] = None) -> List[Dict[str, Any]]:
    day = day or date.today().isoformat()
    return mlb(day) if sport == "mlb" else espn(sport, day)


def apply_mlb(rows: List[Dict[str, Any]], games: List[Dict[str, Any]]) -> Dict[str, int]:
    """Stamp lineup_status / p_start on scored rows (keyed by game_pk + MLB player_id) and fold p_start into p_play."""
    by_pk = {g["game_id"]: g for g in games}
    n = {"in lineup": 0, "not in posted lineup": 0, "lineup not posted": 0, "game not found": 0}
    for r in rows:
        g = by_pk.get(int(r.get("game_pk") or 0))
        status, p = "game not found", P_UNPOSTED
        if g:
            side = next((s for s in g["sides"].values() if s["team"] == r.get("team")), None)
            if side and side["posted"]:
                spot = side["order"].get(str(r.get("player_id")))
                status, p = ("in lineup", P_IN_LINEUP) if spot else ("not in posted lineup", P_NOT_IN_POSTED)
                if spot:
                    r["lineup_spot_live"] = spot
            elif side:
                status, p = "lineup not posted", P_UNPOSTED
        r["lineup_status"], r["p_start"] = status, p
        r["p_play"] = round(r.get("p_play", 1.0) * p, 4)
        if "final_score" in r:
            r["expected_score"] = round(r["final_score"] * r["p_play"], 2)
        n[status] += 1
    return n


def lock_decision(game: Dict[str, Any], now: Optional[datetime] = None) -> str:
    """WAIT | LOCK | LOCK_UNCONFIRMED | PAST_START"""
    now = now or datetime.now(timezone.utc)
    start = datetime.fromisoformat(game["start_utc"].replace("Z", "+00:00"))
    mins = (start - now).total_seconds() / 60.0
    if mins <= 0:
        return "PAST_START"
    if game.get("lineup_posted"):
        return "LOCK"
    return "LOCK_UNCONFIRMED" if mins <= LOCK_FLOOR_MIN else "WAIT"


def snapshot(out_dir: str) -> List[str]:
    """Save today's games with the book's lines, probable goalies and posted lineups, for all four sports.
    Lines cannot be re-fetched after the game, so the night they are not kept is a night of price history lost."""
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%MZ")
    written = []
    for sport in LEAGUE:
        try:
            games = espn(sport, date.today().isoformat())
            if sport == "mlb":
                pk = {g["game_id"]: g for g in mlb(date.today().isoformat())}
                for g in games:                 # ESPN ids differ from statsapi: attach by team pair + start time
                    for q in pk.values():
                        if {s["team"] for s in q["sides"].values()} >= {s["team"] for s in g["sides"].values()}:
                            g["lineups"] = q["sides"]; g["lineup_posted"] = q["lineup_posted"]
            path = d / f"games_{sport}_{stamp}.json"
            path.write_text(json.dumps(games, indent=1))
            written.append(str(path))
        except Exception as e:                  # one dead feed must not cost the other three
            print(f"{sport}: failed ({e})", file=sys.stderr)
    return written


# ── NBA: the starting five ───────────────────────────────────────────────────
# CONFIRMED = ESPN's game roster flags five starters (it does so once the lineups are in, close to tip; the site reads the same flag).
# EXPECTED  = OUR OWN estimate before that: the club's most frequent starters over its last five games, without the men the injury report rules out.
#             It is a guess, not an announcement: only a Confirmed five may keep a day-to-day man on a board (nba_live.py, nba_first_live.py).
NBA_CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
NBA_ROSTER = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{}/roster"
NBA_CACHE = Path.home() / ".cache/dash_nba"
NBA_LAST_N = 5              # the games an Expected five is counted over
NBA_MIN_HISTORY = 3         # fewer than this: no entry
NBA_LOOKBACK_DAYS = 21      # how far back to look for them (covers the All-Star break)
NBA_GAME_STATUS = {"pre": 1, "in": 2, "post": 3}


def _nba_sides(day: str) -> List[Dict[str, Any]]:
    """The day's clubs: [{game_id, team, team_id, game_status}]. Raises when the scoreboard cannot be read."""
    d = _get(ESPN.format(LEAGUE["nba"], day.replace("-", "")))
    if "events" not in d:
        raise ValueError("no events in the scoreboard")
    return [{"game_id": str(e["id"]), "team": c["team"]["abbreviation"], "team_id": str(c["team"]["id"]),
             "game_status": NBA_GAME_STATUS.get(e["status"]["type"].get("state"))}
            for e in d["events"] for c in e["competitions"][0]["competitors"]]


def _nba_flagged(game_id: str, team_id: str) -> List[str]:
    """Player ids ESPN flags as starting this game; [] before the lineups are in (or when the read fails)."""
    try:
        d = _get(f"{NBA_CORE}/events/{game_id}/competitions/{game_id}/competitors/{team_id}/roster")
        return [str(e["playerId"]) for e in d.get("entries", []) if e.get("starter") is True]
    except Exception:
        return []


def _nba_names(team_id: str) -> Dict[str, str]:
    """The club's current roster: {player id: full name}. {} when the read fails."""
    try:
        return {str(a["id"]): a["displayName"] for a in _get(NBA_ROSTER.format(team_id)).get("athletes", [])}
    except Exception:
        return {}


def _nba_name(pid: str) -> Optional[str]:
    try:
        return _get(f"{NBA_CORE}/athletes/{pid}").get("displayName")
    except Exception:
        return None


def _nba_recent_starts(day: str, teams: set) -> Dict[str, List[List[str]]]:
    """{team: [the five who started, newest game first]} over each club's last NBA_LAST_N games before `day`, this season only.
    Read through the box-score / play-by-play cache the boards already keep; only a game missing from it is downloaded."""
    import buckets_backtest as bb          # here, not at the top: baseball and hockey callers do not need them
    import nba_first as nf
    NBA_CACHE.mkdir(parents=True, exist_ok=True)
    d0 = date.fromisoformat(day)
    season_start = max((a for a, _ in bb.RANGE.values() if a <= day), default=day)
    out: Dict[str, List[List[str]]] = {t: [] for t in teams}
    for n in range(1, NBA_LOOKBACK_DAYS + 1):
        d = (d0 - timedelta(days=n)).isoformat()
        short = {t for t in teams if len(out[t]) < NBA_LAST_N}
        if d < season_start or not short:
            break
        for gid in bb.day_events(d, NBA_CACHE):
            if not short & {t["abbr"] for t in bb.box(gid, d, NBA_CACHE)["teams"]}:
                continue
            for ab, five in ((nf.one_game(gid, NBA_CACHE) or {}).get("starters") or {}).items():
                if ab in short and len(five) == 5:
                    out[ab].append([str(p) for p in five])
    return out


def nba_expected_five(starts: List[List[str]], names: Dict[str, str], team: str, injuries: List[Dict[str, Any]]) -> List[str]:
    """Names of the most frequent starters over `starts` (newest first; a tie goes to the more recent start). A man the report rules out
    (out, injured list, doubtful) or who has left the club gives his spot to the next most frequent starter. [] on thin history or no roster."""
    import availability
    if len(starts) < NBA_MIN_HISTORY or not names:
        return []
    count: Dict[str, int] = {}
    for five in starts:                    # newest first, so the dict's order is "most recent start first" and the stable sort keeps it on a tie
        for pid in five:
            count[pid] = count.get(pid, 0) + 1
    ranked = sorted(count, key=lambda pid: -count[pid])
    # started=True asks report_block for the statuses that block at ANY time; a day-to-day man stays in the estimate
    return [names[p] for p in ranked if p in names and not availability.report_block(names[p], team, injuries, started=True)][:5]


def _nba_confirmed(sides: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out = {}
    with ThreadPoolExecutor(8) as ex:
        flagged = list(ex.map(lambda s: _nba_flagged(s["game_id"], s["team_id"]), sides))
    for s, five in zip(sides, flagged):
        if len(five) != 5:
            continue
        names = _nba_names(s["team_id"])
        players = [names.get(p) or _nba_name(p) for p in five]
        if all(players):
            out[s["team"]] = {"status": "Confirmed", "players": players, "game_status": s["game_status"]}
    return out


def nba_confirmed(day: str) -> Dict[str, Dict[str, Any]]:
    """Only the fives ESPN has confirmed, in nba_starters()' shape. {} when ESPN cannot be read. Needs no history and no cache."""
    try:
        return _nba_confirmed(_nba_sides(day))
    except Exception as e:
        print(f"[lineups] nba starters unread: ESPN scoreboard failed ({e})", file=sys.stderr)
        return {}


def nba_starters(day: str) -> Dict[str, Dict[str, Any]]:
    """{ESPN team abbrev: {"status": "Confirmed"|"Expected", "players": [names], "game_status": 1 before | 2 live | 3 final}}.
    Confirmed = ESPN's own starters; Expected = our estimate (see above). A club with neither has no entry. {} when ESPN cannot be read."""
    try:
        sides = _nba_sides(day)
        out = _nba_confirmed(sides)
    except Exception as e:
        print(f"[lineups] nba starters unread: ESPN scoreboard failed ({e})", file=sys.stderr)
        return {}
    waiting = [s for s in sides if s["team"] not in out]
    if not waiting:
        return out
    try:
        import injury_status
        try:
            injuries = injury_status.fetch("nba")
        except Exception as e:             # a dead report removes nobody
            print(f"[lineups] nba injury report unread ({e})", file=sys.stderr)
            injuries = []
        starts = _nba_recent_starts(day, {s["team"] for s in waiting})
        for s in waiting:
            if len(starts[s["team"]]) < NBA_MIN_HISTORY:
                continue
            five = nba_expected_five(starts[s["team"]], _nba_names(s["team_id"]), s["team"], injuries)
            if five:
                out[s["team"]] = {"status": "Expected", "players": five, "game_status": s["game_status"]}
    except Exception as e:                 # the estimate failing must not cost the confirmed fives
        print(f"[lineups] nba expected starters failed ({e})", file=sys.stderr)
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "snapshot":
        for w in snapshot(sys.argv[2]):
            print("wrote", w)
        sys.exit(0)
    sport = sys.argv[1] if len(sys.argv) > 1 else "mlb"
    day = sys.argv[2] if len(sys.argv) > 2 else date.today().isoformat()
    for g in fetch(sport, day):
        s = g["sides"]
        bits = " | ".join(f"{v['team']}: " + (f"lineup {'posted' if v.get('posted') else 'NOT posted'}" if sport == "mlb"
                                              else f"goalie {v.get('probable_goalie') or '?'}") for v in s.values())
        extra = f"  spread {g.get('spread')}  total {g.get('total')}" if sport != "mlb" else ""
        print(f"{g['status']:<12} {bits}{extra}   -> {lock_decision(g) if g['status'] not in ('Final', 'In Progress') else ''}")
