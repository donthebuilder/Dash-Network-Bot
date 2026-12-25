#!/usr/bin/env python3
"""nfl_weather.py (2026-12-25): the forecast is read before kickoff, stored, and the stored one is what scores.

TEST DATA throughout: made-up games, grids and players. No network.
"""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bots", "nfl"))

import polars as pl                 # noqa: E402
import nfl_scoring as S             # noqa: E402
import nfl_weather as W             # noqa: E402

FAILED: list[str] = []
N = 0


def check(name, ok):
    global N
    N += 1
    if not ok:
        FAILED.append(name)


UTC = dt.timezone.utc
NOW = dt.datetime(2099, 11, 1, 12, 0, tzinfo=UTC)
KO = "2099-11-01T18:00Z"


def game(gid, home, away="TST", ko=KO, **kw):
    return {"game_id": gid, "home": home, "away": away, "kickoff": ko, "state": "pre", "indoors": False, "neutral_site": False, **kw}


def grid(kmh=32.18688, temp_c=10.0, start="2099-11-01T00:00:00+00:00"):
    v = lambda x, dur="P2D": {"values": [{"validTime": f"{start}/{dur}", "value": x}]}
    return {"windSpeed": v(kmh), "windGust": v(kmh * 1.5), "temperature": v(temp_c),
            "quantitativePrecipitation": v(48.0), "snowfallAmount": v(0.0)}


class Fake:
    """Answers like the service: a point, then its grid. Counts what it was asked."""
    def __init__(self, g=None, fail=False):
        self.g, self.fail, self.asked = g or grid(), fail, []

    def __call__(self, url):
        self.asked.append(url)
        if self.fail:
            raise TimeoutError("TEST outage")
        return {"properties": {"forecastGridData": "TEST://grid"}} if "/points/" in url else {"properties": self.g}


# ── reading ──────────────────────────────────────────────────────────────────
f = Fake()
out = W.attach([game("1", "NYG"), game("2", "NYJ"), game("3", "DET"), game("4", "DAL")], now=NOW, reader=W.Reader(f))
fc = {g["game_id"]: g["forecast"] for g in out}
check("wind in mph", fc["1"]["wind_mph"] == 20.0)
check("temperature in F", fc["1"]["temp_f"] == 50.0)
check("rain is the game's share of the run of hours", fc["1"]["precip_mm"] == 4.0)
check("stored with its source and time", fc["1"]["source"] == "nws" and fc["1"]["read_at"].startswith("2099-11-01T12:00"))
check("one stadium is asked once (two requests), domes and shut roofs never", len(f.asked) == 2)
check("a dome is indoors", fc["3"]["indoors"] is True and fc["3"].get("wind_mph") is None)
check("a retractable roof not announced is taken as closed, and says so", fc["4"]["indoors"] is True and "not announced" in fc["4"]["roof"])
o = W.attach([game("4", "DAL")], roofs={"DAL": "open"}, now=NOW, reader=W.Reader(Fake()))[0]["forecast"]
check("an announced open roof gets a forecast", o["indoors"] is False and o["wind_mph"] == 20.0)
check("an announced closed roof does not", W.roof_of(game("4", "DAL"), "closed") == (True, "closed"))
o = W.attach([game("5", "JAX", neutral_site=True)], now=NOW, reader=W.Reader(Fake()))[0]["forecast"]
check("a game on another field takes nothing from the home stadium", o.get("wind_mph") is None and o["indoors"] is False)
f = Fake()
o = W.attach([game("6", "BUF", ko="2099-11-20T18:00Z")], now=NOW, reader=W.Reader(f))[0]["forecast"]
check("too far out is not asked", not f.asked and o["note"] == "too far out")
check("every club has a stadium", len(W.VENUES) == 32)

# ── failing soft ─────────────────────────────────────────────────────────────
f = Fake(fail=True)
homes = ["BUF", "CHI", "GB", "DEN", "KC", "PIT"]
out = W.attach([game(h, h) for h in homes], now=NOW, reader=W.Reader(f))
check("an outage leaves no number, never a zero", all(g["forecast"].get("wind_mph") is None for g in out))
check("a dead service is left alone after three", len(f.asked) == W.GIVE_UP_AFTER)
gap = grid(); gap["windSpeed"]["values"][0]["validTime"] = "2099-11-01T00:00:00+00:00/PT19H"
check("a grid that stops mid-game is no forecast", W.attach([game("1", "BUF")], now=NOW, reader=W.Reader(Fake(gap)))[0]["forecast"].get("wind_mph") is None)
check("a malformed grid does not crash", W.attach([game("1", "BUF")], now=NOW, reader=W.Reader(Fake({"windSpeed": {"values": [{"validTime": "TEST", "value": 1}]}})))[0]["forecast"].get("wind_mph") is None)

# ── the stored forecast ──────────────────────────────────────────────────────
stored = {"source": "nws", "indoors": False, "roof": "outdoors", "wind_mph": 7.0, "read_at": "2099-11-01T10:00:00+00:00"}
f = Fake()
later = dt.datetime(2099, 11, 1, 19, 0, tzinfo=UTC)
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=later, reader=W.Reader(f))[0]["forecast"]
check("after kickoff the stored forecast stands and nothing is asked", o == stored and not f.asked)
o = W.attach([game("1", "BUF")], roofs={"BUF": "closed"}, now=later, reader=W.Reader(f))[0]["forecast"]
check("nothing stored = nothing learned after kickoff", o.get("wind_mph") is None and o["indoors"] is False and not f.asked)
o = W.attach([game("1", "BUF", state="in")], prior={"1": stored}, now=NOW, reader=W.Reader(f))[0]["forecast"]
check("a game under way early is started", o == stored and not f.asked)
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=NOW, reader=W.Reader(Fake()))[0]["forecast"]
check("before kickoff an old read is replaced", o["wind_mph"] == 20.0)
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=NOW, reader=W.Reader(Fake(fail=True)))[0]["forecast"]
check("an outage before kickoff keeps the last read and its own time", o["wind_mph"] == 7.0 and o["read_at"] == stored["read_at"])
f = Fake()
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=dt.datetime(2099, 11, 1, 10, 30, tzinfo=UTC), reader=W.Reader(f))[0]["forecast"]
check("a fresh read is used again", o["wind_mph"] == 7.0 and not f.asked)
with tempfile.TemporaryDirectory() as td:
    Path(td, "nfl_week.json").write_text(json.dumps({"season": 2099, "week": 8, "games": [game("1", "BUF", forecast=stored)]}))
    check("the last board gives its forecasts back", W.prior_forecasts(Path(td), "nfl_", 2099, 8) == {"1": stored})
    check("another week's board gives none", W.prior_forecasts(Path(td), "nfl_", 2099, 9) == {})

# ── what scores is what was stored ───────────────────────────────────────────
tbl = pl.DataFrame({"team": ["BUF", "DET", "CHI", "GB"], "wind_mph": [0.0] * 4, "indoors": [0] * 4, "week": [8] * 4})
rows = [game("1", "BUF", forecast={"indoors": False, "wind_mph": 20.0}), game("2", "DET", forecast={"indoors": True}),
        game("3", "CHI", forecast={"indoors": False}), game("4", "GB", forecast={"indoors": False, "wind_mph": 3.0})]
a = W.apply(tbl, rows)
check("rows keep their order", a["team"].to_list() == tbl["team"].to_list())
check("wind: forecast, 0 indoors, typical when missing", a["wind_mph"].to_list() == [20.0, 0.0, W.TYPICAL_WIND_MPH, 3.0])
check("the lane input stays missing indoors and with no forecast", a["fc_wind"].to_list() == [20.0, None, None, 3.0])
kick = S.derive(a)["kick_env"].to_list()
check("kick_env: dome, then calm, then unknown, then windy", kick[1] > kick[3] > kick[2] > kick[0])
none = W.apply(tbl, [game(t, t, forecast={"indoors": False}) for t in tbl["team"]])
check("no forecasts at all = every open-air kicker level, as before", S.derive(none)["kick_env"].n_unique() == 1)

if FAILED:
    print("\n".join(FAILED)); sys.exit(1)
print(f"nfl_weather: {N} checks passed (TEST data)")
