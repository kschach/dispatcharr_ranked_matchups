"""Bowls and the College Football Playoff come from ESPN (season.type 3)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from dispatcharr_ranked_matchups.sources import _espn, ncaaf_postseason as mod
from dispatcharr_ranked_matchups.sources.base import RankingsUnavailable

UTC = timezone.utc
POLL = {"rankings": [
    {"name": "Playoff Committee Rankings", "ranks": [{"current": 9, "team": {"location": "Texas Tech"}}]},
    {"name": "AP Top 25", "ranks": [{"current": 7, "team": {"location": "Texas Tech"}},
                                    {"current": 10, "team": {"location": "Miami"}}]},
]}


def _event(eid, away, home, when, headline, season_type=3, odds=None, state="pre"):
    return {
        "id": eid, "date": when, "season": {"year": 2026, "type": season_type},
        "status": {"type": {"state": state, "completed": state == "post"}},
        "competitions": [{
            "notes": [{"headline": headline}] if headline else [],
            "odds": odds,
            "status": {"type": {"state": state, "completed": state == "post"}},
            "competitors": [
                {"homeAway": "home", "score": "0", "team": {"location": home}},
                {"homeAway": "away", "score": "0", "team": {"location": away}},
            ],
        }],
    }


def _run(monkeypatch, events, now=datetime(2026, 12, 19, 18, 0, tzinfo=UTC), poll=POLL, days=2):
    asked = []

    def get(url, timeout=15.0):
        asked.append(url)
        if url.endswith("/rankings"):
            return poll
        return {"events": events}

    real = _espn.datetime

    class _Clock(real):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(_espn, "datetime", _Clock)
    monkeypatch.setattr(mod, "_http_get", get)
    return mod.NcaafPostseasonSource().fetch_upcoming(days), asked


def test_playoff_game_and_bowl(monkeypatch):
    rows, asked = _run(monkeypatch, [
        _event("1", "Texas Tech", "Miami", "2026-12-20T00:30Z", "College Football Playoff First Round Game"),
        _event("2", "App State", "Middle Tennessee", "2026-12-21T16:00Z", "Myrtle Beach Bowl",
               odds=[None, {"details": "APP -7", "spread": -7.0}]),
    ])
    po, bowl = rows
    assert (po.home, po.away, po.rank_home, po.rank_away) == ("Miami", "Texas Tech", 10, 7)
    assert po.extra["stage"] == "ROUND_OF_16" and po.extra["game_id"] == "1" and po.spread is None
    assert bowl.spread == 7.0 and bowl.extra["stage"] == "BOWL" and bowl.rank_home is None
    assert {r.sport_prefix for r in rows} == {"CFB"}
    assert all("groups=80" in u for u in asked if "scoreboard" in u)


def test_skips_regular_season_undecided_and_finished(monkeypatch):
    rows, _ = _run(monkeypatch, [
        _event("1", "Army", "Navy", "2026-12-19T20:00Z", None, season_type=2),
        _event("2", "TBD", "Utah", "2026-12-20T00:30Z", "College Football Playoff Quarterfinal at the Fiesta Bowl"),
        _event("3", "Iowa", "Tennessee", "2026-12-19T17:00Z", "College Football Playoff First Round Game", state="post"),
    ])
    assert rows == []


@pytest.mark.parametrize("headline,stage", [
    ("College Football Playoff First Round Game", "ROUND_OF_16"),
    ("College Football Playoff Quarterfinal at the Rose Bowl Game", "QUARTER_FINAL"),
    ("College Football Playoff Semifinal at the Capital One Orange Bowl", "SEMI_FINAL"),
    ("College Football Playoff National Championship Presented by AT&T", "FINAL"),
    ("Pop-Tarts Bowl", "BOWL"),
    (None, "BOWL"),
])
def test_stage(headline, stage):
    assert mod._stage(headline) == stage


def test_no_requests_outside_the_postseason(monkeypatch):
    rows, asked = _run(monkeypatch, [], now=datetime(2026, 10, 3, 18, 0, tzinfo=UTC))
    assert rows == [] and asked == []


def test_failed_poll_is_an_outage(monkeypatch):
    with pytest.raises(RankingsUnavailable):
        _run(monkeypatch, [_event("1", "Texas Tech", "Miami", "2026-12-20T00:30Z", "Bowl")], poll=None)
