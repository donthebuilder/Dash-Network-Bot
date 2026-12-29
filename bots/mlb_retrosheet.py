#!/usr/bin/env python3
"""mlb_retrosheet.py -- one season of baseball, play by play, from Retrosheet's public event files, as tidy tables.

BY HAND ONLY (.github/workflows/mlb-retrosheet.yml has no schedule: Retrosheet publishes a season once, in December). Nothing reads the tables yet.

    python3 bots/mlb_retrosheet.py --season 2026 --work SCRATCH --out OUT_DIR

THE CREDIT IS A CONDITION OF USE. Retrosheet lets anybody use its data, commercially too, if the statement in CREDIT "appears prominently". It is
written beside the tables as NOTICE.txt, and any page that shows a number from them has to show it.

WHAT IS DOWNLOADED (one request a file, into --work, never committed): events/<season>eve.zip (regular season), events/<season>post.zip (postseason),
downloads/biodata.zip (people, parks, umpires). Nothing under /gamelogs/ or /boxesetc/: the site's robots.txt closes both. The game facts a game log
would give (umpires, weather, attendance, length) are in the event files.
From MLB's own public service, which this repo already reads: the season's schedule (the final scores and the game ids), the clubs' batting totals, and
the player list. They check the parse and give the ids; no play comes from them.

THE TABLES (gzipped CSV, one header line; an unknown value is an empty cell, never a 0)
  games               one row a game. start_time is the park's local clock. Weather is what was recorded at the park: temp_f, wind_dir (tolf, tocf,
                      torf = blowing out; fromlf, fromcf, fromrf = in; ltor, rtol = across), wind_mph, sky, precip, field_cond.
  plate_appearances   one row a finished turn at bat. outs, bases (on1 / on2 / on3 = the runner's id) and the score are BEFORE the play; runs,
                      outs_made and rbi are what the play itself brought. result is one of RESULTS; event is Retrosheet's own code, word for word.
  running_plays       everything that happened between those: steals, pickoffs, wild pitches, balks. Without it the runs and outs do not add up.
  lineups             the men who started: spot 1-9 (0 = a pitcher who does not bat), position in words.
  people              Retrosheet id -> name, hands and MLB's id, for every player and umpire in the season. mlb_id is empty when there is no sure match.
game_type is on every table: 'regular' and the postseason rounds are never to be added together by accident.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import re
import sys
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator

SITE = "https://www.retrosheet.org"
MLB = "https://statsapi.mlb.com/api/v1"
AGENT = {"User-Agent": "dash-data-loader"}
CREDIT = ('The information used here was obtained free of charge from and is copyrighted by Retrosheet.  Interested parties may contact Retrosheet at '
          '"www.retrosheet.org".')
RESULTS = ("single", "double", "triple", "home_run", "walk", "strikeout", "hit_by_pitch", "out_in_play", "error", "fielders_choice", "interference")
POSITIONS = {1: "P", 2: "C", 3: "1B", 4: "2B", 5: "3B", 6: "SS", 7: "LF", 8: "CF", 9: "RF", 10: "DH"}
# Retrosheet's club code -> MLB's club id
CLUBS = {"ANA": 108, "ARI": 109, "BAL": 110, "BOS": 111, "CHN": 112, "CIN": 113, "CLE": 114, "COL": 115, "DET": 116, "HOU": 117, "KCA": 118, "LAN": 119,
         "WAS": 120, "NYN": 121, "ATH": 133, "PIT": 134, "SDN": 135, "SEA": 136, "SFN": 137, "SLN": 138, "TBA": 139, "TEX": 140, "TOR": 141, "MIN": 142,
         "PHI": 143, "ATL": 144, "CHA": 145, "MIA": 146, "NYA": 147, "MIL": 158}
COLUMNS = {
    "games": ["game_id", "game_pk", "game_type", "date", "game_number", "away", "home", "away_score", "home_score", "park_id", "park", "city", "start_time",
              "day_night", "temp_f", "wind_dir", "wind_mph", "sky", "precip", "field_cond", "ump_home", "ump_1b", "ump_2b", "ump_3b", "ump_lf", "ump_rf",
              "attendance", "minutes", "win_pitcher", "loss_pitcher", "save_pitcher"],
    "plate_appearances": ["game_id", "game_type", "pa", "inning", "half", "bat_team", "fld_team", "batter", "bat_hand", "bat_order", "pitcher",
                          "pit_hand", "outs", "on1", "on2", "on3", "bat_score", "fld_score", "balls", "strikes", "pitches", "event", "result",
                          "ball_type", "location", "runs", "rbi", "outs_made"],
    "running_plays": ["game_id", "game_type", "before_pa", "inning", "half", "bat_team", "fld_team", "batter", "pitcher", "outs", "on1", "on2", "on3",
                      "event", "runs", "outs_made"],
    "lineups": ["game_id", "game_type", "team", "home", "bat_order", "player", "position"],
    "people": ["retro_id", "kind", "name", "bats", "throws", "birth_date", "mlb_id"],
}


# ---- one event code -------------------------------------------------------------------------------------------------------------------------------

def _split(text: str, mark: str) -> list[str]:
    """Split on `mark`, leaving whatever is inside brackets alone."""
    out, depth, cur = [], 0, ""
    for ch in text:
        depth += (ch == "(") - (ch == ")")
        if ch == mark and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _error_kept_him_safe(notes: str) -> bool:
    """The brackets after an out: an error in them cancels the out, unless a clean put-out follows in brackets of its own."""
    groups = re.findall(r"\(([^)]*)\)", notes)
    clean = any(re.fullmatch(r"\d+(/.*)?", g) for g in groups)
    return not clean and any(re.match(r"\d*E\d", g) for g in groups)


BASE = {"1": 1, "2": 2, "3": 3, "H": 4, "B": 0}


def read_event(event: str) -> dict[str, Any]:
    """What one event code did: {result (None = not the end of the turn), moves {from: to}, outs {from}, rbi {from}, ball_type, location}.
    Bases are 0 = the batter, 1-3, 4 = scored. A runner who is not named stayed where he was."""
    body, _, moves_text = re.sub(r"[!?#]", "", event).partition(".")
    basic, *mods = _split(body, "/")
    result, plus = None, ""
    moves: dict[int, int] = {}
    outs: set[int] = set()

    if m := re.match(r"(IW|I|W|K\d*)(?:\+(.*))?$", basic):
        code, plus = m.group(1), m.group(2) or ""
        if code[0] == "K":
            result = "strikeout"
            outs.add(0)
        else:
            result, moves[0] = "walk", 1
    elif basic.startswith("HP"):
        result, moves[0] = "hit_by_pitch", 1
    elif re.match(r"(HR|H)\d*$", basic):
        result, moves[0] = "home_run", 4
    elif re.match(r"(DGR|D)\d*$", basic):
        result, moves[0] = "double", 2
    elif re.match(r"S\d*$", basic):
        result, moves[0] = "single", 1
    elif re.match(r"T\d*$", basic):
        result, moves[0] = "triple", 3
    elif re.match(r"FC\d*", basic):
        result, moves[0] = "fielders_choice", 1
    elif basic == "C":
        result, moves[0] = "interference", 1
    elif re.match(r"\d*E\d", basic):
        result, moves[0] = "error", 1
    elif re.match(r"\d", basic):
        result = "out_in_play"
        for base in re.findall(r"\(([B123])\)", basic):
            outs.add(BASE[base])
        if "E" in basic or (basic.endswith(")") and 0 not in outs):
            moves[0] = 1
        else:
            outs.add(0)
    elif re.match(r"(SB|CS|PO|DI|OA|PB|WP|BK|FLE)", basic):
        plus = basic
    else:
        raise ValueError(f"unknown play {event!r}")

    for part in plus.split(";"):
        if m := re.match(r"SB([23H])", part):
            to = BASE[m.group(1)]
            moves[to - 1] = to
        elif m := re.match(r"(CS|POCS)([23H])(.*)", part):
            to = BASE[m.group(2)]
            if _error_kept_him_safe(m.group(3)):
                moves[to - 1] = to
            else:
                outs.add(to - 1)
        elif m := re.match(r"PO([123])(.*)", part):
            if not _error_kept_him_safe(m.group(2)):
                outs.add(BASE[m.group(1)])

    no_rbi: set[int] = set()
    for adv in filter(None, moves_text.split(";")):
        m = re.match(r"([B123])([-X])([123H])(.*)", adv)
        if not m:
            raise ValueError(f"unknown advance {adv!r} in {event!r}")
        start, to = BASE[m.group(1)], BASE[m.group(3)]
        if m.group(2) == "-" or _error_kept_him_safe(m.group(4)):
            moves[start] = to
            outs.discard(start)
        else:
            outs.add(start)
            moves.pop(start, None)
        if "(NR)" in m.group(4) or "(NORBI)" in m.group(4):
            no_rbi.add(start)
    for start in outs:
        moves.pop(start, None)

    # a run on a finished turn is a run batted in unless Retrosheet marks it (NR), and it marks every one that is not (2026: every club's total is MLB's)
    rbi = {s for s, to in moves.items() if to == 4} - no_rbi if result else set()

    ball_type = location = None
    if result not in (None, "walk", "strikeout", "hit_by_pitch", "interference"):
        for x in mods:
            if m := re.fullmatch(r"(BG|BP|BL|BF|G|F|L|P)?(\d+[A-Z]*)?[+-]*", x):
                ball_type, location = ball_type or m.group(1), location or m.group(2)
        kinds = {"G": "ground", "BG": "bunt_ground", "BP": "bunt_pop", "BL": "bunt_line", "BF": "bunt_fly", "F": "fly", "L": "line", "P": "pop"}
        ball_type = kinds.get(ball_type or "")
    return {"result": result, "moves": moves, "outs": outs, "rbi": rbi, "ball_type": ball_type, "location": location}


# ---- one game --------------------------------------------------------------------------------------------------------------------------------------

def games_in(lines: Iterable[str]) -> Iterator[list[list[str]]]:
    game: list[list[str]] = []
    for row in csv.reader(lines):
        if row and row[0] == "id" and game:
            yield game
            game = []
        if row:
            game.append(row)
    if game:
        yield game


def _known(value: str | None, *unknown: str) -> str | None:
    return None if value in (None, "", "unknown", "(none)", *unknown) else value


def read_game(rows: list[list[str]], hands: dict[str, tuple[str, str]], parks: dict[str, dict]) -> dict[str, Any]:
    """One game's records as rows of the four game tables, plus `faults`: anything that does not add up."""
    gid = rows[0][1]
    info = {r[1]: r[2] for r in rows if r[0] == "info" and len(r) > 2}
    kind, teams = info.get("gametype", ""), (info["visteam"], info["hometeam"])
    faults: list[str] = []
    order: list[dict[str, int]] = [{}, {}]                # side -> {man: spot in the order}
    at_spot: list[dict[int, str]] = [{}, {}]
    pitcher: list[str | None] = [None, None]
    score, lineups, plate, running = [0, 0], [], [], []
    bases: dict[int, str] = {}
    half, outs, pa = None, 0, 0
    bat_hand: dict[str, str] = {}
    pit_hand: dict[str, str] = {}

    for r in rows:
        if r[0] in ("start", "sub"):
            man, side, spot, pos = r[1], int(r[3]), int(r[4]), int(r[5])
            if r[0] == "start":
                lineups.append({"game_id": gid, "game_type": kind, "team": teams[side], "home": side, "bat_order": spot, "player": man,
                                "position": POSITIONS[pos]})
            elif spot and half and half[1] == side:         # a pinch runner takes the base of the man he runs for
                bases = {b: man if who == at_spot[side].get(spot) else who for b, who in bases.items()}
            if spot:
                order[side][man], at_spot[side][spot] = spot, man
            if pos == 1:
                pitcher[side] = man
        elif r[0] == "badj":
            bat_hand[r[1]] = r[2]
        elif r[0] == "padj":
            pit_hand[r[1]] = r[2]
        elif r[0] == "radj":
            if half is not None and outs == 3:              # the extra-inning runner is written before the half's first play
                half, outs, bases = None, 0, {}
            bases[int(r[2])] = r[1]
        elif r[0] == "play" and r[6] != "NP":
            inning, side, batter, count, pitches, event = int(r[1]), int(r[2]), r[3], r[4], r[5], r[6]
            if half != (inning, side):
                if half is not None:
                    if outs != 3:
                        faults.append(f"{gid} {half}: {outs} outs")
                    bases = {}
                half, outs = (inning, side), 0
            throws = pitcher[1 - side]
            row = {"game_id": gid, "game_type": kind, "inning": inning, "half": "bottom" if side else "top", "bat_team": teams[side],
                   "fld_team": teams[1 - side], "batter": batter, "pitcher": throws, "outs": outs, "event": event,
                   **{f"on{b}": bases.get(b) for b in (1, 2, 3)}}
            did = read_event(event)
            if any(b and b not in bases for b in (*did["moves"], *did["outs"])):
                faults.append(f"{gid} {inning}/{side} {event}: a runner who is not there")
            after = {b: who for b, who in bases.items() if b not in did["moves"] and b not in did["outs"]}
            if did["moves"].get(0) == 1:                    # a full base behind him pushes the men ahead along: Retrosheet leaves that unsaid
                for b in (1, 2):
                    if b not in after:
                        break
                    did["moves"][b] = b + 1
                    del after[b]
            runs = 0
            for start, to in did["moves"].items():
                who = batter if start == 0 else bases.get(start)
                if to == 4:
                    runs += 1
                elif to in after:
                    faults.append(f"{gid} {inning}/{side} {event}: two men on {to}")
                else:
                    after[to] = who
            row |= {"runs": runs, "outs_made": len(did["outs"])}
            if did["result"]:
                pa += 1
                p_hand = pit_hand.get(throws) or hands.get(throws, (None, None))[1]
                b_hand = bat_hand.pop(batter, None) or hands.get(batter, (None, None))[0]
                if b_hand == "B":
                    b_hand = {"R": "L", "L": "R"}.get(p_hand)
                known = re.fullmatch(r"[0-3][0-2]", count)
                plate.append({**row, "pa": pa, "bat_hand": b_hand, "pit_hand": p_hand, "bat_order": order[side].get(batter), "bat_score": score[side],
                              "fld_score": score[1 - side], "balls": count[0] if known else None, "strikes": count[1] if known else None,
                              "pitches": pitches or None, "result": did["result"], "ball_type": did["ball_type"], "location": did["location"],
                              "rbi": len(did["rbi"])})
            else:
                running.append({**row, "before_pa": pa + 1})
            bases, outs = after, outs + len(did["outs"])
            score[side] += runs
            if outs > 3:
                faults.append(f"{gid} {inning}/{side}: {outs} outs")

    park = parks.get(info.get("site", ""), {})
    game = {"game_id": gid, "game_type": kind, "date": info["date"].replace("/", "-"), "game_number": info.get("number"), "away": teams[0], "home": teams[1],
            "away_score": score[0], "home_score": score[1], "park_id": info.get("site"), "park": park.get("name"), "city": park.get("city"),
            "start_time": _known(info.get("starttime"), "0:00"), "day_night": _known(info.get("daynight")), "temp_f": _known(info.get("temp"), "0"),
            "wind_dir": _known(info.get("winddir")), "wind_mph": _known(info.get("windspeed"), "-1"), "sky": _known(info.get("sky")),
            "precip": _known(info.get("precip")), "field_cond": _known(info.get("fieldcond")), "ump_home": _known(info.get("umphome")),
            **{f"ump_{b}": _known(info.get(f"ump{b}")) for b in ("1b", "2b", "3b", "lf", "rf")}, "attendance": _known(info.get("attendance"), "0"),
            "minutes": _known(info.get("timeofgame"), "0"), "win_pitcher": _known(info.get("wp")), "loss_pitcher": _known(info.get("lp")),
            "save_pitcher": _known(info.get("save"))}
    return {"games": [game], "plate_appearances": plate, "running_plays": running, "lineups": lineups, "faults": faults}


def read_season(zips: list[zipfile.ZipFile], parks: dict[str, dict]) -> dict[str, list]:
    hands: dict[str, tuple[str, str]] = {}
    out: dict[str, list] = defaultdict(list)
    for z in zips:
        for name in z.namelist():
            if name.upper().endswith(".ROS"):
                for r in csv.reader(io.StringIO(z.read(name).decode("latin-1"))):
                    if len(r) > 4:
                        hands[r[0]] = (r[3], r[4])
    for z in zips:
        for name in sorted(z.namelist()):
            if re.search(r"\.EV[A-Z]$", name.upper()):
                for rows in games_in(io.StringIO(z.read(name).decode("latin-1"))):
                    for table, got in read_game(rows, hands, parks).items():
                        out[table] += got
    order = {g["game_id"]: (g["date"], g["game_id"]) for g in out["games"]}
    for table in ("games", "plate_appearances", "running_plays", "lineups"):
        out[table].sort(key=lambda r: order[r["game_id"]])  # stable: a game keeps its own order
    return out


# ---- people and the two id joins ---------------------------------------------------------------------------------------------------------------------

def _plain(name: str) -> str:
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", name))


def people(tables: dict[str, list], bio: list[dict], mlb_players: list[dict]) -> list[dict]:
    """Every player and umpire of the season. A player's MLB id needs the same birth date AND the same last name (or, if a name is spelled two ways, the
    same first name), and exactly one man who fits: anything less is left empty."""
    players = {r[c] for r in tables["plate_appearances"] for c in ("batter", "pitcher")} | {r["player"] for r in tables["lineups"]}
    players |= {r[c] for t in ("plate_appearances", "running_plays") for r in tables[t] for c in ("on1", "on2", "on3") if r[c]}
    umps = {g[c] for g in tables["games"] for c in COLUMNS["games"] if c.startswith("ump_") and g[c]}
    born: dict[str, list[dict]] = defaultdict(list)
    for p in mlb_players:
        born[(p.get("birthDate") or "").replace("-", "")].append(p)
    out = []
    for b in bio:
        kind = "player" if b["id"] in players else "umpire" if b["id"] in umps else None
        if not kind:
            continue
        same_day = born.get(b["birthdate"], []) if kind == "player" and b["birthdate"] else []
        fits = [p for p in same_day if _plain(p.get("lastName", "")) == _plain(b["lastname"])]
        if len(fits) != 1:
            firsts = {_plain(b["usename"]), _plain(b["fullname"].split(" ")[0])}
            fits = [p for p in (fits or same_day) if {_plain(p.get("firstName", "")), _plain(p.get("useName", ""))} & firsts]
        out.append({"retro_id": b["id"], "kind": kind, "name": f"{b['usename']} {b['lastname']}", "bats": b["bats"], "throws": b["throws"],
                    "birth_date": b["birthdate"], "mlb_id": fits[0]["id"] if len(fits) == 1 else None})
    return sorted(out, key=lambda r: (r["kind"], r["retro_id"]))


def add_game_pk(games: list[dict], schedule: dict) -> dict[tuple, dict]:
    """MLB's game id on each game, by date, home club and the game's place in the day. Returns the finished MLB games no row matched."""
    club = {v: k for k, v in CLUBS.items()}
    by_day: dict[tuple, dict[int, dict]] = defaultdict(dict)
    for day in schedule.get("dates", []):
        for g in day["games"]:
            if g["status"]["codedGameState"] in ("F", "O") and "score" in g["teams"]["home"]:
                by_day[(g["officialDate"], club.get(g["teams"]["home"]["team"]["id"]))][g["gamePk"]] = g
    left = {}
    for key, found in by_day.items():
        for n, g in enumerate(sorted(found.values(), key=lambda g: g["gameNumber"]), 1):
            left[(*key, n)] = g
    for r in games:
        g = left.pop((r["date"], r["home"], max(1, int(r["game_number"] or 0))), None)
        r["game_pk"] = g["gamePk"] if g else None
        r["_mlb_score"] = (g["teams"]["away"]["score"], g["teams"]["home"]["score"]) if g else None
    return left


# ---- the check, the files -------------------------------------------------------------------------------------------------------------------------------

def club_totals(tables: dict[str, list]) -> dict[str, Counter]:
    """Each club's regular-season batting totals out of our own rows."""
    names = {"home_run": "homeRuns", "double": "doubles", "triple": "triples", "strikeout": "strikeOuts", "walk": "baseOnBalls", "hit_by_pitch": "hitByPitch"}
    out: dict[str, Counter] = defaultdict(Counter)
    for r in tables["plate_appearances"]:
        if r["game_type"] == "regular":
            c = out[r["bat_team"]]
            c["plateAppearances"] += 1
            c["runs"] += r["runs"]
            c["rbi"] += r["rbi"]
            c["hits"] += r["result"] in ("single", "double", "triple", "home_run")
            if r["result"] in names:
                c[names[r["result"]]] += 1
    for r in tables["running_plays"]:
        if r["game_type"] == "regular":
            out[r["bat_team"]]["runs"] += r["runs"]
    return out


def check(tables: dict[str, list], mlb_totals: dict[str, dict], unmatched: dict) -> bool:
    """Print our count beside MLB's. True when the games, the scores and every club's home runs agree
    and every play adds up."""
    reg = [g for g in tables["games"] if g["game_type"] == "regular"]
    wrong = [g for g in reg if g["_mlb_score"] and g["_mlb_score"] != (g["away_score"], g["home_score"])]
    no_id = [g["game_id"] for g in reg if not g["game_pk"]]
    print(f"\nregular-season games: {len(reg)} here, {len(reg) - len(no_id) + len(unmatched)} finished at MLB; "
          f"{len(no_id)} of ours with no MLB game {no_id[:5]}; {len(unmatched)} of MLB's not here {list(unmatched)[:5]}")
    print(f"final scores that differ: {len(wrong)} {[g['game_id'] for g in wrong[:10]]}")
    print(f"plays that do not add up: {len(tables['faults'])}")
    for f in tables["faults"][:20]:
        print("   ", f)
    ours = club_totals(tables)
    stats = ["plateAppearances", "runs", "hits", "doubles", "triples", "homeRuns", "baseOnBalls", "strikeOuts", "hitByPitch", "rbi"]
    print("league total, ours / MLB's (clubs that differ):")
    for s in stats:
        off = {t: ours[t][s] - m[s] for t, m in mlb_totals.items() if ours[t][s] != m[s]}
        print(f"  {s:17} {sum(c[s] for c in ours.values()):7} / {sum(m[s] for m in mlb_totals.values()):7}  ({len(off)}) {off if off else ''}")
    print("home runs by club, ours / MLB's: " + ", ".join(f"{t} {ours[t]['homeRuns']}/{mlb_totals[t]['homeRuns']}" for t in sorted(mlb_totals)))
    same_hr = len(mlb_totals) == 30 and all(ours[t]["homeRuns"] == m["homeRuns"] for t, m in mlb_totals.items())
    return not (wrong or no_id or unmatched or tables["faults"]) and same_hr


def write(tables: dict[str, list], out: Path, season: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "NOTICE.txt").write_text(CREDIT + "\n")
    counts = {}
    for name, cols in COLUMNS.items():
        text = io.StringIO()
        w = csv.DictWriter(text, cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(tables[name])
        path = out / f"{name}.csv.gz"
        path.write_bytes(gzip.compress(text.getvalue().encode(), 9, mtime=0))   # no clock in it: the same season gives the same bytes
        counts[name] = {"rows": len(tables[name]), "columns": cols}
        print(f"  {path.name:28} {len(tables[name]):7} rows  {path.stat().st_size / 1024:8.0f} KB")
    (out / "index.json").write_text(json.dumps({"season": season, "credit": CREDIT, "tables": counts}, indent=1) + "\n")


def _get(url: str, **params) -> Any:
    import requests
    r = requests.get(url, params=params, headers=AGENT, timeout=120)
    r.raise_for_status()
    return r


def _zip(name: str, work: Path) -> zipfile.ZipFile:
    path = work / Path(name).name
    if not path.exists():
        path.write_bytes(_get(f"{SITE}/{name}").content)
        time.sleep(2)
    return zipfile.ZipFile(path)


def _csv(z: zipfile.ZipFile, name: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8", "replace"))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--work", type=Path, required=True, help="scratch folder for the downloads; never commit it")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    bio = _zip("downloads/biodata.zip", a.work)
    parks = {p["site"]: p for p in _csv(bio, "ballparks0.csv")}
    tables = read_season([_zip(f"events/{a.season}eve.zip", a.work), _zip(f"events/{a.season}post.zip", a.work)], parks)

    schedule = {"dates": []}
    for kind in ("R", "F,D,L,W"):
        schedule["dates"] += _get(f"{MLB}/schedule", sportId=1, season=a.season, gameType=kind, startDate=f"{a.season}-03-01", endDate=f"{a.season}-11-30",
                                  fields="dates,date,games,gamePk,officialDate,gameNumber,status,codedGameState,teams,home,away,team,id,score").json()["dates"]
    unmatched = add_game_pk(tables["games"], schedule)
    tables["people"] = people(tables, _csv(bio, "biofile0.csv"), _get(f"{MLB}/sports/1/players", season=a.season).json()["people"])
    club = {v: k for k, v in CLUBS.items()}
    totals = _get(f"{MLB}/teams/stats", season=a.season, sportIds=1, group="hitting", stats="season", gameType="R").json()["stats"][0]["splits"]
    good = check(tables, {club[s["team"]["id"]]: s["stat"] for s in totals}, unmatched)
    men = [p for p in tables["people"] if p["kind"] == "player"]
    missing = [p["name"] for p in men if not p["mlb_id"]]
    print(f"MLB ids: {len(men) - len(missing)} of {len(men)} players; none for {missing[:20]}\n")
    write(tables, a.out, a.season)
    if not good:
        print("THE CHECK DID NOT PASS: the files are written for a look, and the job must not save them.")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
