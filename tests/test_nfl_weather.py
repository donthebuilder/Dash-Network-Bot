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
import weather_nws as X             # noqa: E402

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
out = W.attach([game("1", "NYG"), game("2", "NYJ"), game("3", "DET"), game("4", "DAL")], now=NOW, reader=X.Reader(f))
fc = {g["game_id"]: g["forecast"] for g in out}
check("wind in mph", fc["1"]["wind_mph"] == 20.0)
check("temperature in F", fc["1"]["temp_f"] == 50.0)
check("rain is the game's share of the run of hours", fc["1"]["rain_mm"] == 4.0)
check("stored with its source and time", fc["1"]["source"] == "nws" and fc["1"]["taken_at"].startswith("2099-11-01T12:00"))
check("one stadium is asked once (two requests), domes and shut roofs never", len(f.asked) == 2)
check("a dome is indoors", fc["3"]["indoors"] is True and fc["3"].get("wind_mph") is None)
check("a retractable roof not announced is taken as closed, and says so", fc["4"]["indoors"] is True and "not announced" in fc["4"]["roof"])
o = W.attach([game("4", "DAL")], roofs={"DAL": "open"}, now=NOW, reader=X.Reader(Fake()))[0]["forecast"]
check("an announced open roof gets a forecast", o["indoors"] is False and o["wind_mph"] == 20.0)
check("an announced closed roof does not", W.roof_of(game("4", "DAL"), "closed") == (True, "closed"))
o = W.attach([game("5", "JAX", neutral_site=True)], now=NOW, reader=X.Reader(Fake()))[0]["forecast"]
check("a game on another field takes nothing from the home stadium", o.get("wind_mph") is None and o["indoors"] is False)
f = Fake()
o = W.attach([game("6", "BUF", ko="2099-11-20T18:00Z")], now=NOW, reader=X.Reader(f))[0]["forecast"]
check("too far out is not asked", not f.asked and o["none"] == "too far out")
check("every club has a stadium", len(W.VENUES) == 32)

# ── failing soft ─────────────────────────────────────────────────────────────
f = Fake(fail=True)
homes = ["BUF", "CHI", "GB", "DEN", "KC", "PIT"]
out = W.attach([game(h, h) for h in homes], now=NOW, reader=X.Reader(f))
check("an outage leaves no number, never a zero", all(g["forecast"].get("wind_mph") is None for g in out))
check("a dead service is left alone after three", len(f.asked) == X.GIVE_UP_AFTER)
gap = grid(); gap["windSpeed"]["values"][0]["validTime"] = "2099-11-01T00:00:00+00:00/PT19H"
check("a grid that stops mid-game is no forecast", W.attach([game("1", "BUF")], now=NOW, reader=X.Reader(Fake(gap)))[0]["forecast"].get("wind_mph") is None)
check("a malformed grid does not crash", W.attach([game("1", "BUF")], now=NOW, reader=X.Reader(Fake({"windSpeed": {"values": [{"validTime": "TEST", "value": 1}]}})))[0]["forecast"].get("wind_mph") is None)

# ── the stored forecast ──────────────────────────────────────────────────────
stored = {**X.empty(False, "outdoors", ""), "none": None, "source": "nws", "indoors": False, "roof": "outdoors", "wind_mph": 7.0, "taken_at": "2099-11-01T10:00:00+00:00"}
f = Fake()
later = dt.datetime(2099, 11, 1, 19, 0, tzinfo=UTC)
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=later, reader=X.Reader(f))[0]["forecast"]
check("after kickoff the stored forecast stands and nothing is asked", o == stored and not f.asked)
o = W.attach([game("1", "BUF")], roofs={"BUF": "closed"}, now=later, reader=X.Reader(f))[0]["forecast"]
check("nothing stored = nothing learned after kickoff", o.get("wind_mph") is None and o["indoors"] is False and not f.asked)
o = W.attach([game("1", "BUF", state="in")], prior={"1": stored}, now=NOW, reader=X.Reader(f))[0]["forecast"]
check("a game under way early is started", o == stored and not f.asked)
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=NOW, reader=X.Reader(Fake()))[0]["forecast"]
check("before kickoff an old read is replaced", o["wind_mph"] == 20.0)
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=NOW, reader=X.Reader(Fake(fail=True)))[0]["forecast"]
check("an outage before kickoff keeps the last read and its own time", o["wind_mph"] == 7.0 and o["taken_at"] == stored["taken_at"])
f = Fake()
o = W.attach([game("1", "BUF")], prior={"1": stored}, now=dt.datetime(2099, 11, 1, 10, 30, tzinfo=UTC), reader=X.Reader(f))[0]["forecast"]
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

# ── the lane term (nfl_scoring.wind_points) ──────────────────────────────────
def pts(market, winds, col="fc_wind"):
    d = pl.DataFrame({col: winds}, schema={col: pl.Float64})
    return d.select(S.wind_points(S.MODELS[market], d.columns).alias("p"))["p"].to_list()


for mk in ("REC_YDS", "REC"):
    p = pts(mk, [None, 0.0, 10.0, 14.0, 60.0])
    check(f"{mk}: nothing indoors, with no forecast, or up to 10 mph", p[:3] == [0.0, 0.0, 0.0])
    check(f"{mk}: more wind takes more off, never past the cap", 0 > p[3] > p[4] == -S.MODELS[mk]["wind"]["cap"])
check("the size is the fitted one", abs(pts("REC_YDS", [14.0])[0] + 3.0) < 1e-9)
check("lanes the held-back games did not back carry no term", not any("wind" in S.MODELS[m] for m in ("TD", "PASS_YDS", "RUSH_YDS", "RUSH_ATT")))
check("a table with only the in-game wind gets no term", pl.DataFrame({"wind_mph": [30.0]}).select(S.wind_points(S.MODELS["REC"], ["wind_mph"]).alias("p"))["p"].to_list() == [0.0])

# the board and the backtest agree: twenty equal men, one in a windy game
import nfl_bot as B                 # noqa: E402
men = pl.DataFrame({"player_id": [f"T{i:02d}" for i in range(24)], "team": ["BUF"] * 12 + ["DET"] * 12, "position": ["WR"] * 24, "week": [8] * 24,
                    "f_target_share": [i % 12 / 40 for i in range(24)], "f_receptions": [float(i % 12) for i in range(24)], "f_targets": [i % 12 * 1.5 for i in range(24)]})
windy = W.apply(men, [game("1", "BUF", away="X", forecast={"indoors": False, "wind_mph": 22.0}), game("2", "DET", away="Y", forecast={"indoors": True})])
calm = W.apply(men, [game("1", "BUF", away="X", forecast={"indoors": False}), game("2", "DET", away="Y", forecast={"indoors": True})])
one = {"REC": S.MODELS["REC"]}
sc = lambda t: dict(B.score_all(t, True, t, models=one)["REC"]["df"].select("player_id", "score").iter_rows())
w, c = sc(windy), sc(calm)
check("live: a man in the wind drops, his equal indoors does not move", w["T06"] < c["T06"] and all(w[f"T{i}"] == c[f"T{i}"] for i in range(12, 24)))
check("live: no forecast scores exactly as before the term", c == sc(men))
b = dict(S.score(windy, "REC").select("player_id", "score").iter_rows())
check("the backtest's score ranks them the same way", all((b["T06"] > b[k]) == (w["T06"] > w[k]) for k in ("T17", "T18", "T19", "T16")))
check("the stored forecast scored twice gives the same board", sc(windy) == w)

if FAILED:
    print("\n".join(FAILED)); sys.exit(1)
print(f"nfl_weather: {N} checks passed (TEST data)")
