"""
Current-season team ratings, adjusted for strength of schedule.

    Adj PPP Diff = team's PPP diff + its 3P luck + its FT luck
                   + mean of its opponents' luck-adjusted PPP diffs
                   - league home edge * (home games - away games) / games

PPP diff is points scored minus points allowed per possession.  The league home
edge is the mean home-minus-away PPP diff per game.

Luck credits a team for the shooting its opponents did against it, compared with
the league-average percentage:

    3P luck = (opponents' 3P% - league 3P%) * opponents' 3PA per possession * 3
    FT luck = (opponents' FT% - league FT%) * opponents' FTA per possession

An opponent is rated on every adjustment except its own schedule: its PPP diff,
3P luck, FT luck and venue adjustment, all excluding its games against the team
being rated.  Each opponent counts once per game played against it.  Neutral-site
games count toward neither the home edge nor a team's home or away games.

Box scores come from ESPN's public JSON API, which reports no possession count,
so each game's possessions are estimated from both teams' box scores.
"""
from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from scraper import current_season_year

logger = logging.getLogger(__name__)

ESPN_BASE_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_REGULAR_SEASON = 2
EASTERN = ZoneInfo("America/New_York")
REQUEST_DELAY_SECONDS = 0.25
RECHECK_DAYS = timedelta(days=3)
STALE_AFTER = timedelta(hours=1)

# ESPN abbreviation → team name.  Games involving anyone else (e.g. All-Star
# teams) are not rated.
TEAM_NAMES = {
    "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets",
    "CHA": "Charlotte Hornets", "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers",
    "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets", "DET": "Detroit Pistons",
    "GS": "Golden State Warriors", "HOU": "Houston Rockets", "IND": "Indiana Pacers",
    "LAC": "LA Clippers", "LAL": "Los Angeles Lakers", "MEM": "Memphis Grizzlies",
    "MIA": "Miami Heat", "MIL": "Milwaukee Bucks", "MIN": "Minnesota Timberwolves",
    "NO": "New Orleans Pelicans", "NY": "New York Knicks", "OKC": "Oklahoma City Thunder",
    "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
    "POR": "Portland Trail Blazers", "SA": "San Antonio Spurs", "SAC": "Sacramento Kings",
    "TOR": "Toronto Raptors", "UTAH": "Utah Jazz", "WSH": "Washington Wizards",
}

# When this process last refreshed successfully.  Only decides whether the page
# should trigger a refresh, so losing it on restart costs one extra refresh.
_last_refresh: datetime | None = None


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def _fetch_json(path: str, **params) -> dict:
    resp = requests.get(f"{ESPN_BASE_URL}/{path}", params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _dates_to_check(season_year: int, latest_stored: str | None, today: date) -> list[date]:
    """Days to look for new games on: ESPN's scoreboard only accepts one day at a time.

    Starts a few days before the latest stored game, to pick up late box scores.
    """
    start = date(season_year - 1, 10, 1)
    if latest_stored:
        start = max(start, date.fromisoformat(latest_stored) - RECHECK_DAYS)
    end = min(today, date(season_year, 6, 30))
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _made_attempted(stats: dict[str, str], shot: str) -> tuple[int, int]:
    made, attempted = stats[f"{shot}Made-{shot}Attempted"].split("-")
    return int(made), int(attempted)


def _estimate_possessions(stats: dict[str, str]) -> float:
    """FGA + 0.44 * FTA - OREB + TO for one team, from an ESPN box score."""
    fga = _made_attempted(stats, "fieldGoals")[1]
    fta = _made_attempted(stats, "freeThrows")[1]
    return fga + 0.44 * fta - int(stats["offensiveRebounds"]) + int(stats["totalTurnovers"])


def _parse_box_score(summary: dict) -> dict:
    """Possessions and shooting totals for a game, from its ESPN summary."""
    stats = {
        team["homeAway"]: {s["name"]: s["displayValue"] for s in team["statistics"]}
        for team in summary["boxscore"]["teams"]
    }
    box = {
        # Per team: the mean of the two estimates, since teams alternate possessions.
        "possessions": (_estimate_possessions(stats["home"]) + _estimate_possessions(stats["away"])) / 2,
    }
    for side in ("home", "away"):
        box[f"{side}_three_made"], box[f"{side}_three_att"] = _made_attempted(stats[side], "threePointFieldGoals")
        box[f"{side}_ft_made"], box[f"{side}_ft_att"] = _made_attempted(stats[side], "freeThrows")
    return box


def _rateable_competition(event: dict) -> dict | None:
    """Return the event's competition if it is a finished game between NBA teams."""
    competition = event["competitions"][0]
    if event["season"]["type"] != ESPN_REGULAR_SEASON:
        return None
    if not competition["status"]["type"]["completed"]:
        return None
    if any(c["team"]["abbreviation"] not in TEAM_NAMES for c in competition["competitors"]):
        return None
    return competition


def refresh_games(conn, today: date | None = None) -> int:
    """Store any finished regular-season games not yet in the DB; return how many.

    Commits after each game, so a failure partway keeps what was already fetched.
    """
    global _last_refresh
    today = today or datetime.now(EASTERN).date()
    season_year = current_season_year(today)
    # Rows stored before shooting totals existed count as missing, so they get re-fetched.
    rows = conn.execute(
        "SELECT game_id, game_date FROM current_season_games "
        "WHERE season_year = ? AND home_three_att IS NOT NULL",
        (season_year,),
    ).fetchall()
    known = {r["game_id"] for r in rows}
    latest_stored = max((r["game_date"] for r in rows), default=None)

    added = 0
    for day in _dates_to_check(season_year, latest_stored, today):
        time.sleep(REQUEST_DELAY_SECONDS)
        for event in _fetch_json("scoreboard", dates=f"{day:%Y%m%d}")["events"]:
            competition = _rateable_competition(event)
            if competition is None or event["id"] in known:
                continue
            time.sleep(REQUEST_DELAY_SECONDS)
            try:
                box = _parse_box_score(_fetch_json("summary", event=event["id"]))
            except (KeyError, ValueError) as exc:
                # Box scores can lag the final score; the next refresh retries.
                logger.warning("No usable box score for ESPN game %s: %r", event["id"], exc)
                continue

            sides = {c["homeAway"]: c for c in competition["competitors"]}
            played_at = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
            conn.execute(
                """
                INSERT OR REPLACE INTO current_season_games
                    (game_id, season_year, game_date, home_team, away_team,
                     home_points, away_points, possessions, neutral_site,
                     home_three_made, home_three_att, home_ft_made, home_ft_att,
                     away_three_made, away_three_att, away_ft_made, away_ft_att)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["id"], season_year, played_at.astimezone(EASTERN).date().isoformat(),
                    sides["home"]["team"]["abbreviation"], sides["away"]["team"]["abbreviation"],
                    int(sides["home"]["score"]), int(sides["away"]["score"]),
                    box["possessions"], int(bool(competition.get("neutralSite"))),
                    box["home_three_made"], box["home_three_att"], box["home_ft_made"], box["home_ft_att"],
                    box["away_three_made"], box["away_three_att"], box["away_ft_made"], box["away_ft_att"],
                ),
            )
            conn.commit()
            added += 1

    _last_refresh = datetime.now()
    logger.info("Current season: stored %d new games", added)
    return added


def is_stale() -> bool:
    return _last_refresh is None or datetime.now() - _last_refresh > STALE_AFTER


# ---------------------------------------------------------------------------
# Ratings
# ---------------------------------------------------------------------------

def league_home_edge(games: list[dict]) -> float:
    """Mean home-minus-away PPP diff per game.  The away figure is just its negative."""
    diffs = [
        (g["home_points"] - g["away_points"]) / g["possessions"]
        for g in games if not g["neutral_site"]
    ]
    return sum(diffs) / len(diffs) if diffs else 0.0


def league_percentage(games: list[dict], shot: str) -> float:
    """League-wide make rate for *shot* ("three" or "ft"), over all attempts."""
    made = sum(g[f"home_{shot}_made"] + g[f"away_{shot}_made"] for g in games)
    attempted = sum(g[f"home_{shot}_att"] + g[f"away_{shot}_att"] for g in games)
    return made / attempted if attempted else 0.0


def _team_game(g: dict, team: str, opponent: str) -> dict:
    """One game from *team*'s point of view."""
    return {
        "opponent": g[f"{opponent}_team"],
        "points": g[f"{team}_points"],
        "allowed": g[f"{opponent}_points"],
        "possessions": g["possessions"],
        # +1 for a road game, -1 for a home game, 0 at a neutral site.
        "venue_sign": 0 if g["neutral_site"] else (-1 if team == "home" else 1),
        "opp_three_made": g[f"{opponent}_three_made"],
        "opp_three_att": g[f"{opponent}_three_att"],
        "opp_ft_made": g[f"{opponent}_ft_made"],
        "opp_ft_att": g[f"{opponent}_ft_att"],
    }


def build_table(games: list[dict]) -> list[dict]:
    """Return one row per team, sorted by adjusted PPP diff."""
    home_edge = league_home_edge(games)
    league_three = league_percentage(games, "three")
    league_ft = league_percentage(games, "ft")
    played = defaultdict(list)  # team -> [_team_game(...), ...]
    home_counts = defaultdict(int)
    away_counts = defaultdict(int)
    for g in games:
        played[g["home_team"]].append(_team_game(g, "home", "away"))
        played[g["away_team"]].append(_team_game(g, "away", "home"))
        if not g["neutral_site"]:
            home_counts[g["home_team"]] += 1
            away_counts[g["away_team"]] += 1

    # (opp% - league%) * attempts simplifies to makes - league% * attempts.
    def three_luck(rows):
        points = sum(r["opp_three_made"] - league_three * r["opp_three_att"] for r in rows) * 3
        return points / sum(r["possessions"] for r in rows)

    def ft_luck(rows):
        points = sum(r["opp_ft_made"] - league_ft * r["opp_ft_att"] for r in rows)
        return points / sum(r["possessions"] for r in rows)

    def ppp_diff(rows):
        return sum(r["points"] - r["allowed"] for r in rows) / sum(r["possessions"] for r in rows)

    # Remove the diff a league-average team would gain or lose from this mix
    # of venues: +home_edge per home game and -home_edge per away game.
    def venue(rows):
        return home_edge * sum(r["venue_sign"] for r in rows) / len(rows)

    def non_schedule_diff(team, excluding):
        rows = [r for r in played[team] if r["opponent"] != excluding]
        # An opponent with no other games so far is treated as league average.
        if not rows:
            return 0.0
        return ppp_diff(rows) + three_luck(rows) + ft_luck(rows) + venue(rows)

    table = []
    for team, rows in played.items():
        games_played = len(rows)
        possessions = sum(r["possessions"] for r in rows)
        own_diff = ppp_diff(rows)
        own_three_luck = three_luck(rows)
        own_ft_luck = ft_luck(rows)
        opp_diff = sum(non_schedule_diff(r["opponent"], team) for r in rows) / games_played
        venue_adj = venue(rows)
        total_adj = own_three_luck + own_ft_luck + opp_diff + venue_adj
        table.append({
            "team": TEAM_NAMES.get(team, team),
            "games": games_played,
            "wins": sum(1 for r in rows if r["points"] > r["allowed"]),
            "losses": sum(1 for r in rows if r["points"] < r["allowed"]),
            "home": home_counts[team],
            "away": away_counts[team],
            "ppp": sum(r["points"] for r in rows) / possessions,
            "opp_ppp": sum(r["allowed"] for r in rows) / possessions,
            "ppp_diff": own_diff,
            "three_luck": own_three_luck,
            "ft_luck": own_ft_luck,
            "schedule_adj": opp_diff,
            "venue_adj": venue_adj,
            "total_adj": total_adj,
            "adj_ppp_diff": own_diff + total_adj,
        })
    table.sort(key=lambda row: row["adj_ppp_diff"], reverse=True)
    for rank, row in enumerate(table, 1):
        row["rank"] = rank
    return table


def get_stats(conn, today: date | None = None) -> dict:
    """The current season's table plus the context the page displays with it."""
    season_year = current_season_year(today or datetime.now(EASTERN).date())
    games = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM current_season_games "
            "WHERE season_year = ? AND home_three_att IS NOT NULL",
            (season_year,),
        )
    ]
    return {
        "season": f"{season_year - 1}-{season_year % 100:02d}",
        "game_count": len(games),
        "through": max((g["game_date"] for g in games), default=None),
        "home_edge": league_home_edge(games),
        "league_three_pct": league_percentage(games, "three"),
        "league_ft_pct": league_percentage(games, "ft"),
        "teams": build_table(games),
        "stale": is_stale(),
    }
