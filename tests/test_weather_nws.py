#!/usr/bin/env python3
"""weather_nws.py (2026-12-25): one weather reader for football and baseball, one snapshot shape, one source.

TEST DATA throughout: made-up games and grids, a throwaway cache file. No network: the reader is handed a stand-in.
"""
import datetime as dt
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "bots"), str(ROOT / "bots" / "nfl")]

import mlb_dashboard as M           # noqa: E402
import nfl_weather as F             # noqa: E402
import weather_nws as X             # noqa: E402

FAILED: list[str] = []
N = 0


def check(name, ok):
    global N
    N += 1
    if not ok:
        FAILED.append(name)


def refuse(url):
    raise AssertionError(f"TEST: the network was asked: {url}")


X._get_json = refuse
UTC = dt.timezone.utc
NOW = dt.datetime(2099, 6, 1, 15, 0, tzinfo=UTC)
START = "2099-06-01T23:05:00Z"
at = lambda h, m=0, d=1: dt.datetime(2099, 6, d, h, m, tzinfo=UTC)


def layer(*vals, start="2099-06-01T00:00:00+00:00", dur="P3D"):
    if len(vals) == 1:
        return {"values": [{"validTime": f"{start}/{dur}", "value": vals[0]}]}
    return {"values": [{"validTime": f"2099-06-01T{23 + i:02d}:00:00+00:00/PT1H" if i == 0 else f"2099-06-02T{i - 1:02d}:00:00+00:00/PT1H", "value": v}
                       for i, v in enumerate(vals)]}


GRID = {"windSpeed": layer(24.14016), "windDirection": layer(265), "windGust": layer(32.18688), "temperature": layer(30.0),
        "apparentTemperature": layer(31.0), "relativeHumidity": layer(55), "probabilityOfPrecipitation": layer(20),
        "quantitativePrecipitation": layer(0.0), "snowfallAmount": layer(0.0)}


class NotHere(Exception):
    response = type("R", (), {"status_code": 404})()


class Fake:
    def __init__(self, grid=GRID, exc=None):
        self.grid, self.exc, self.asked = grid, exc, []

    def __call__(self, url):
        self.asked.append(url)
        if self.exc:
            raise self.exc
        return {"properties": {"forecastGridData": "TEST://grid"}} if "/points/" in url else {"properties": self.grid}


def snap(f, **kw):
    a = {"indoors": False, "roof": "open", "hours": 1, "now": NOW, "reader": X.Reader(f), **kw}
    return X.snapshot(40.0, -80.0, START, **a)


# ── the shape ────────────────────────────────────────────────────────────────
s = snap(Fake())
check("every key, in every snapshot", all(set(x) == set(X.KEYS) for x in (
    s, X.empty(True, "dome", "indoors"), snap(Fake(exc=TimeoutError())), F.attach([{"game_id": "1", "home": "BUF", "away": "T", "kickoff": START}], now=NOW, reader=X.Reader(Fake()))[0]["forecast"])))
check("the numbers, in US units", (s["wind_mph"], s["gust_mph"], s["temp_f"], s["feels_like_f"], s["humidity_pct"], s["wind_deg"], s["rain_chance"]) == (15.0, 20.0, 86.0, 87.8, 55, 265, 20))
check("source, time, hours, and no reason", (s["source"], s["hours"], s["none"], s["taken_at"]) == ("nws", 1, None, "2099-06-01T15:00:00+00:00"))
w = X.parse_grid({**GRID, "windDirection": layer(350, 10, 350, 10), "probabilityOfPrecipitation": layer(10, 60, 20, 0)}, X.instant(START), 4)
check("350 and 10 degrees average to north, not south", w["wind_deg"] == 0)
check("the chance of rain is the highest hour", w["rain_chance"] == 60)

# ── outside the area ─────────────────────────────────────────────────────────
f = Fake()
o = snap(f, country="Canada", roof="retractable")
check("a named country that is not the US is not asked", o["none"] == X.OUTSIDE and not f.asked and o["roof"] == "retractable")
r = X.Reader(Fake(exc=NotHere()))
o = snap(None, reader=r)
check("a place the service does not cover says so, and is not an outage", o["none"] == X.OUTSIDE and r.misses == 0)
o = snap(Fake(exc=TimeoutError()))
check("an outage is not 'outside'", o["none"] == "no forecast")
g = {"game_id": "1", "home": "NO", "away": "T", "kickoff": START, "neutral_site": True, "indoors": False, "venue_country": "France"}
check("a football game abroad says the same", F.attach([g], now=NOW, reader=X.Reader(Fake()))[0]["forecast"]["none"] == X.OUTSIDE)

# ── baseball through the shared reader ───────────────────────────────────────
with tempfile.TemporaryDirectory() as td:
    db = M.CacheDB(Path(td) / "test.sqlite")
    ask = lambda f, now, pk=1, country="USA", roof="open", start=START: M.game_forecast(db, pk, 37.8, -122.4, start, roof, country, now=now, reader=X.Reader(f))
    f = Fake()
    first = ask(f, NOW)
    check("a first build asks twice (the point, the grid)", len(f.asked) == 2 and first["wind_mph"] == 15.0)
    f = Fake({**GRID, "windSpeed": layer(0.0)})
    check("a second build inside the hour asks nothing and scores the same", ask(f, NOW + dt.timedelta(minutes=59)) == first and not f.asked)
    second = ask(f, NOW + dt.timedelta(minutes=61))
    check("after an hour it is read again", len(f.asked) == 2 and second["wind_mph"] == 0.0)
    f = Fake()
    check("from first pitch on the last one stands and nothing is asked", ask(f, at(23, 5)) == second and not f.asked)
    check("a game first seen after it began learns nothing", ask(f, at(23, 30), pk=2)["none"] == X.NOT_STORED and not f.asked)
    M.GAME_FORECASTS.clear()
    check("a game whose rows were frozen earlier keeps its snapshot in the run's log", M.stored_forecasts(db, [1, 99]) == {"1": second})

    ws = M.weather_summary(first, "SF")
    check("the scores read the snapshot: a west wind blows out in San Francisco",
          (ws.temp_f, ws.wind_mph, ws.wind_direction_label, ws.wind_boost, ws.weather_source, ws.precip_chance) == (86.0, 15.0, "out to CF", 0.06, "nws", 0.2))
    check("hot and out", abs(ws.environment_boost - 0.12) < 1e-9)

    f = Fake()
    tor = ask(f, NOW, pk=3, country="Canada", roof="retractable")
    ws = M.weather_summary(tor, "TOR")
    check("Toronto: no forecast, and the snapshot says why", tor["none"] == X.OUTSIDE and not f.asked)
    check("Toronto: no adjustment", (ws.temp_f, ws.wind_mph, ws.wind_boost, ws.environment_boost, ws.weather_source) == (None, None, 0.0, 0.0, "none"))
    row = M.enrich_weather_payload_for_website([{"player_id": 1, "roof": ws.roof, "weather_temp_f": ws.temp_f, "weather_wind_mph": ws.wind_mph, "weather_wind_boost": ws.wind_boost, "weather_source": ws.weather_source}])[0]
    check("Toronto: the published effect is unknown, not zero", row["weather_hr_effect_pct"] is None and row["weather_has_data"] is False)
    out = M.weather_summary(ask(Fake(exc=TimeoutError()), NOW, pk=4), "SF")
    check("an outage: no adjustment, no crash", (out.temp_f, out.wind_boost, out.environment_boost, out.weather_source) == (None, 0.0, 0.0, "none"))
    dome = M.weather_summary(ask(f, NOW, pk=5, roof="dome"), "TB")
    check("a dome is not asked", dome.weather_source == "dome" and dome.temp_f is None and not f.asked)
    db.close()

# ── one source, for good ─────────────────────────────────────────────────────
# Every bot module but the hand-run backfill: broader than following imports, so nothing a schedule can reach slips by.
HOSTS = re.compile(r"open-meteo\.com|openweathermap\.org", re.I)
HAND_RUN = "backfill_weather"
bad = [str(p.relative_to(ROOT)) for p in [*(ROOT / "bots").rglob("*.py"), *(ROOT / "scripts").rglob("*"), *(ROOT / ".github").glob("*/*")]
       if p.is_file() and p.stem != HAND_RUN and p.parent.name != "workflows-disabled" and p.suffix != ".pyc" and HOSTS.search(p.read_text(errors="ignore"))]
check(f"no other weather service in anything the bot runs: {bad}", not bad)
calls = [str(p.relative_to(ROOT)) for p in [*(ROOT / "bots").rglob("*.py"), *(ROOT / ".github" / "workflows").glob("*.yml"), *(ROOT / ".github" / "scripts").glob("*")]
         if p.is_file() and p.stem != HAND_RUN and re.search(rf"import {HAND_RUN}|from {HAND_RUN}|{HAND_RUN}\.py", p.read_text(errors="ignore"))]
check(f"nothing calls the hand-run backfill: {calls}", not calls)

if FAILED:
    print("\n".join(FAILED)); sys.exit(1)
print(f"weather_nws: {N} checks passed (TEST data)")
