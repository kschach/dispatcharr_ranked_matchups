"""NCAA Football bowls and the College Football Playoff, from ESPN's
unofficial site.api.espn.com. No API key required.

`NcaafSource` reads CollegeFootballData with `seasonType=regular`, which ends
at the conference championships, so without this source no bowl or playoff
game ever reaches the slate. ESPN is used rather than CFBD's
`seasonType=postseason` because it costs nothing against the 1,000-call
monthly key, and one scoreboard page already carries the teams, the round and
the betting line.

  - /scoreboard?dates=YYYYMMDD&groups=80, per day through `_espn`. `groups=80`
    is FBS; without it the page mixes in lower-division playoff games. A
    `dates=` range answers without events (measured 2026-12-19).
  - `season.type` 3 is the postseason. The regular source owns type 2,
    conference championships included, so no game comes from both.
  - The playoff round is in `notes[0].headline`:
      "College Football Playoff First Round Game"
      "College Football Playoff Quarterfinal at the Rose Bowl ..."
      "College Football Playoff Semifinal at the ..."
      "College Football Playoff National Championship ..."
    Any other headline is a bowl.

There is no bracket simulation, so no importance signal: a playoff game scores
on its round, ranks and spread, a bowl on being one, ranks and spread.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import requests

from .base import GameRow, SportSource, attach_poll_ranks
from .ncaaf import NcaafSource
from .._util import http_get_json
from ._espn import (
    event_identity,
    extract_espn_scoreboard_event,
    fetch_espn_poll,
    sweep_upcoming_events,
    upcoming_window,
)

logger = logging.getLogger("plugins.dispatcharr_ranked_matchups.ncaaf_postseason")

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"
SCOREBOARD_URL = f"{ESPN_BASE}/scoreboard"

# Bowls start mid-December and the final is in January. Outside those months
# the sweep would ask for a page a day, every refresh, to find nothing.
POSTSEASON_MONTHS = frozenset({12, 1})

_PLAYOFF_ROUND_RE = re.compile(
    r"^\s*(?:College\s+Football\s+Playoff|CFP)\s+(?:[-\u2013]\s*)?"
    r"(?P<round>First\s+Round|Quarterfinal|Semifinal|National\s+Championship)\b",
    re.IGNORECASE,
)

# The stage vocabulary `scoring.score_game` already gives points and a label.
_ROUND_TO_STAGE = {
    "first round": "ROUND_OF_16",
    "quarterfinal": "QUARTER_FINAL",
    "semifinal": "SEMI_FINAL",
    "national championship": "FINAL",
}


def _http_get(url: str, timeout: float = 15.0) -> Optional[Dict[str, Any]]:
    """Patch point for this module's HTTP; the body is `_util.http_get_json`."""
    return http_get_json(requests, url, log=logger, tag="ncaaf_postseason", timeout=timeout)


def _fbs_page(url: str) -> Optional[Dict[str, Any]]:
    """One scoreboard day for all of FBS. `_espn` builds the day URL from a
    bare endpoint, so the group is added to the finished URL here."""
    return _http_get(f"{url}&groups=80")


def _team_canonical_name(team_obj: Dict[str, Any]) -> str:
    """`team.location`, the school name EPG titles use and CFBD's own spelling
    ("Texas Tech", not "Texas Tech Red Raiders"). "" for an undecided playoff
    slot, which ESPN lists as a team called TBD: there is no game to match to
    a channel until both teams are known."""
    name = (team_obj.get("location") or team_obj.get("name") or "").strip()
    return "" if name.upper() == "TBD" else name


def _headline(event: Dict[str, Any]) -> Optional[str]:
    notes = event["competitions"][0].get("notes") or []
    first = notes[0] if notes and isinstance(notes[0], dict) else {}
    return first.get("headline")


def _stage(headline: Optional[str]) -> str:
    """The playoff round, or BOWL for every other postseason game."""
    m = _PLAYOFF_ROUND_RE.match(headline or "")
    if not m:
        return "BOWL"
    return _ROUND_TO_STAGE[re.sub(r"\s+", " ", m.group("round").lower())]


def _spread(event: Dict[str, Any]) -> Optional[float]:
    """Absolute point spread of the first listed line, or None."""
    for line in event["competitions"][0].get("odds") or []:
        if not isinstance(line, dict):
            continue
        try:
            return abs(float(line["spread"]))
        except (KeyError, TypeError, ValueError):
            continue
    return None


class NcaafPostseasonSource(SportSource):
    # The same AP poll over the same teams as the regular-season source.
    rank_field_size = NcaafSource.rank_field_size

    @property
    def sport_prefix(self) -> str:
        return "CFB"

    @property
    def sport_label(self) -> str:
        return "NCAA Football Postseason"

    def _fetch_rankings(self) -> Dict[str, int]:
        return fetch_espn_poll(
            _http_get, f"{ESPN_BASE}/rankings", _team_canonical_name,
            prefer=lambda p: "AP" in (p.get("name") or "").split(),
        )

    def fetch_upcoming(self, days_ahead: int = 7) -> List[GameRow]:
        window = upcoming_window(days_ahead)
        if POSTSEASON_MONTHS.isdisjoint({window.first_day.month, window.last_day.month}):
            return []

        def to_row(event: Dict[str, Any]) -> Optional[GameRow]:
            if (event.get("season") or {}).get("type") != 3:
                return None
            rec = extract_espn_scoreboard_event(event, team_namer=_team_canonical_name)
            if rec is None or rec["start_time"] is None:
                return None
            headline = _headline(event)
            return GameRow(
                sport_prefix=self.sport_prefix,
                sport_label=self.sport_label,
                home=rec["home"],
                away=rec["away"],
                rank_home=None,
                rank_away=None,
                start_time=rec["start_time"],
                spread=_spread(event),
                extra={
                    "game_id": event_identity(event),
                    "headline": headline,
                    "stage": _stage(headline),
                },
            )

        return attach_poll_ranks(
            sweep_upcoming_events(_fbs_page, SCOREBOARD_URL, days_ahead, to_row),
            self._fetch_rankings,
        )
