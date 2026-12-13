"""
Current-season ratings tests — tests/test_current_season.py
Run with: pytest tests/test_current_season.py
"""

from datetime import date

import pytest

import db as db_module
from db import db_conn, init_db
import app as app_module
import services.current_season_service as service


def _game(home, away, home_points, away_points, possessions=100.0, neutral=0,
          home_three=(0, 0), away_three=(0, 0), home_ft=(0, 0), away_ft=(0, 0)):
    return {
        "home_team": home, "away_team": away,
        "home_points": home_points, "away_points": away_points,
        "possessions": possessions, "neutral_site": neutral,
        "home_three_made": home_three[0], "home_three_att": home_three[1],
        "away_three_made": away_three[0], "away_three_att": away_three[1],
        "home_ft_made": home_ft[0], "home_ft_att": home_ft[1],
        "away_ft_made": away_ft[0], "away_ft_att": away_ft[1],
    }


def _event(game_id, home="BOS", away="NY", season_type=2, completed=True, neutral=False):
    return {
        "id": game_id,
        "date": "2026-10-31T01:00Z",
        "season": {"type": season_type},
        "competitions": [{
            "neutralSite": neutral,
            "status": {"type": {"completed": completed}},
            "competitors": [
                {"homeAway": "home", "score": "110", "team": {"abbreviation": home}},
                {"homeAway": "away", "score": "100", "team": {"abbreviation": away}},
            ],
        }],
    }


def _team_box(side, fga=90, fta=25, oreb=10, turnovers=14, threes="12-35", ftm=20):
    stats = {
        "fieldGoalsMade-fieldGoalsAttempted": f"40-{fga}",
        "threePointFieldGoalsMade-threePointFieldGoalsAttempted": threes,
        "freeThrowsMade-freeThrowsAttempted": f"{ftm}-{fta}",
        "offensiveRebounds": str(oreb),
        "totalTurnovers": str(turnovers),
    }
    return {"homeAway": side, "statistics": [{"name": k, "displayValue": v} for k, v in stats.items()]}


def _summary(**home_stats):
    return {"boxscore": {"teams": [_team_box("away"), _team_box("home", **home_stats)]}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", str(tmp_path / "test_nba.db"))
    monkeypatch.setattr(service, "_last_refresh", None)
    monkeypatch.setattr(service, "REQUEST_DELAY_SECONDS", 0)
    init_db()
    with app_module.app.test_client() as c:
        yield c


@pytest.fixture
def fake_espn(monkeypatch):
    """Serve the given events on one day's scoreboard; record every request."""
    state = {"events": [], "days": [], "summaries": [], "summary": _summary()}

    def fetch(path, **params):
        if path == "scoreboard":
            state["days"].append(params["dates"])
            return {"events": state["events"] if params["dates"] == "20261030" else []}
        state["summaries"].append(params["event"])
        return state["summary"]

    monkeypatch.setattr(service, "_fetch_json", fetch)
    return state


def test_estimate_possessions():
    stats = _team_box("home")["statistics"]
    parsed = {s["name"]: s["displayValue"] for s in stats}
    assert service._estimate_possessions(parsed) == pytest.approx(90 + 11 - 10 + 14)


def test_build_table_matches_hand_calculation():
    games = [_game("A", "B", 110, 100), _game("B", "C", 105, 95), _game("C", "A", 100, 100)]
    rows = {r["team"]: r for r in service.build_table(games)}

    assert service.league_home_edge(games) == pytest.approx((0.10 + 0.10 + 0.0) / 3)
    edge = service.league_home_edge(games)
    a = rows["A"]
    assert a["ppp_diff"] == pytest.approx(0.05)
    # A's opponents: B excluding A is +0.10 (beat C); C excluding A is -0.10 (lost to B).
    assert a["schedule_adj"] == pytest.approx(0.0)
    assert (a["home"], a["away"]) == (1, 1)
    assert a["venue_adj"] == pytest.approx(0.0)
    assert a["adj_ppp_diff"] == pytest.approx(0.05)
    assert (a["wins"], a["losses"]) == (1, 0)
    assert rows["C"]["venue_adj"] == pytest.approx(0.0)
    assert edge > 0


def test_opponent_with_no_other_games_is_league_average():
    rows = {r["team"]: r for r in service.build_table([_game("A", "B", 110, 100)])}
    assert rows["A"]["schedule_adj"] == 0.0
    # All of A's margin is the home edge in a one-game league.
    assert rows["A"]["adj_ppp_diff"] == pytest.approx(0.0)


def test_neutral_site_games_have_no_venue_effect():
    games = [_game("A", "B", 110, 100), _game("A", "C", 120, 100, neutral=1)]
    assert service.league_home_edge(games) == pytest.approx(0.10)
    rows = {r["team"]: r for r in service.build_table(games)}
    assert (rows["C"]["home"], rows["C"]["away"]) == (0, 0)
    assert rows["C"]["venue_adj"] == 0.0
    assert (rows["A"]["home"], rows["A"]["away"]) == (1, 0)


def test_build_table_is_ranked_by_adjusted_diff():
    games = [_game("A", "B", 110, 100), _game("B", "C", 120, 100), _game("C", "A", 100, 90)]
    table = service.build_table(games)
    adjusted = [r["adj_ppp_diff"] for r in table]
    assert adjusted == sorted(adjusted, reverse=True)
    assert [r["rank"] for r in table] == [1, 2, 3]


def test_luck_matches_the_percentage_formula():
    # A allows 40/100 threes and 20/25 FTs; B allows 30/100 and 15/25.
    # League rates are 35% and 70%, over 100 possessions.
    games = [_game("A", "B", 100, 100, home_three=(30, 100), away_three=(40, 100),
                   home_ft=(15, 25), away_ft=(20, 25))]
    rows = {r["team"]: r for r in service.build_table(games)}
    assert service.league_percentage(games, "three") == pytest.approx(0.35)
    assert service.league_percentage(games, "ft") == pytest.approx(0.70)
    assert rows["A"]["three_luck"] == pytest.approx((0.40 - 0.35) * 100 / 100 * 3)
    assert rows["A"]["ft_luck"] == pytest.approx((0.80 - 0.70) * 25 / 100)
    assert rows["B"]["three_luck"] == pytest.approx(-rows["A"]["three_luck"])
    assert rows["B"]["ft_luck"] == pytest.approx(-rows["A"]["ft_luck"])


def test_schedule_includes_opponent_venue_excluding_games_against_the_team():
    # Without its game against A, B has a home win over C, a home tie with D and
    # a neutral-site tie with E.
    games = [
        _game("A", "B", 100, 100),
        _game("B", "C", 112, 100),
        _game("B", "D", 100, 100),
        _game("B", "E", 100, 100, neutral=1),
    ]
    rows = {r["team"]: r for r in service.build_table(games)}
    edge = 0.12 / 3  # three non-neutral games
    # B's diff is +0.04, and two home games in three remove 2/3 of the home edge.
    assert rows["A"]["schedule_adj"] == pytest.approx(0.04 - edge * 2 / 3)


def test_adjusted_diff_adds_luck_and_schedule_uses_adjusted_opponents():
    # B's opponents shot hot in its game against C, so B rates better than its margin.
    games = [
        _game("A", "B", 100, 100, home_three=(35, 100), away_three=(35, 100)),
        _game("B", "C", 100, 100, home_three=(30, 100), away_three=(40, 100)),
    ]
    rows = {r["team"]: r for r in service.build_table(games)}
    league = service.league_percentage(games, "three")
    b_luck_vs_c = (40 - league * 100) * 3 / 100
    assert rows["A"]["ppp_diff"] == 0.0
    assert rows["A"]["schedule_adj"] == pytest.approx(b_luck_vs_c)
    a = rows["A"]
    assert a["total_adj"] == pytest.approx(
        a["three_luck"] + a["ft_luck"] + a["schedule_adj"] + a["venue_adj"]
    )
    assert a["adj_ppp_diff"] == pytest.approx(a["ppp_diff"] + a["total_adj"])


def test_refresh_backfills_rows_without_shooting_totals(client, fake_espn):
    fake_espn["events"] = [_event("1")]
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO current_season_games (game_id, season_year, game_date, home_team, "
            "away_team, home_points, away_points, possessions) "
            "VALUES ('1', 2027, '2026-10-30', 'BOS', 'NY', 110, 100, 105.0)"
        )
        conn.commit()
        assert service.get_stats(conn, today=date(2026, 11, 1))["teams"] == []
        assert service.refresh_games(conn, today=date(2026, 11, 1)) == 1
        assert conn.execute("SELECT COUNT(*) FROM current_season_games").fetchone()[0] == 1
        assert len(service.get_stats(conn, today=date(2026, 11, 1))["teams"]) == 2


def test_dates_start_at_season_opening_with_no_stored_games():
    days = service._dates_to_check(2027, None, date(2026, 11, 1))
    assert (days[0], days[-1]) == (date(2026, 10, 1), date(2026, 11, 1))


def test_dates_recheck_days_before_latest_stored_game():
    days = service._dates_to_check(2027, "2026-10-30", date(2026, 11, 1))
    assert (days[0], days[-1]) == (date(2026, 10, 27), date(2026, 11, 1))


def test_dates_stop_at_end_of_season():
    days = service._dates_to_check(2026, "2026-04-12", date(2026, 9, 1))
    assert days[-1] == date(2026, 6, 30)


def test_refresh_stores_only_rateable_new_games(client, fake_espn):
    fake_espn["events"] = [
        _event("1"),
        _event("2", season_type=1),          # preseason
        _event("3", completed=False),        # not finished
        _event("4", home="EAST", away="WEST"),  # not NBA teams
        _event("5", neutral=True),
    ]
    with db_conn() as conn:
        assert service.refresh_games(conn, today=date(2026, 11, 1)) == 2
        rows = conn.execute("SELECT * FROM current_season_games ORDER BY game_id").fetchall()
    assert [r["game_id"] for r in rows] == ["1", "5"]
    assert rows[0]["season_year"] == 2027
    assert rows[0]["game_date"] == "2026-10-30"  # 01:00 UTC is the previous evening in ET
    assert (rows[0]["home_team"], rows[0]["home_points"], rows[0]["away_points"]) == ("BOS", 110, 100)
    assert rows[0]["possessions"] == pytest.approx(105.0)
    assert (rows[0]["away_three_made"], rows[0]["away_three_att"]) == (12, 35)
    assert (rows[0]["home_ft_made"], rows[0]["home_ft_att"]) == (20, 25)
    assert (rows[0]["neutral_site"], rows[1]["neutral_site"]) == (0, 1)


def test_refresh_fetches_each_box_score_once(client, fake_espn):
    fake_espn["events"] = [_event("1")]
    with db_conn() as conn:
        service.refresh_games(conn, today=date(2026, 11, 1))
        assert service.refresh_games(conn, today=date(2026, 11, 1)) == 0
    assert fake_espn["summaries"] == ["1"]
    assert fake_espn["days"][-6] == "20261027"  # second refresh starts from the recheck window


def test_refresh_skips_game_without_box_score_and_retries_later(client, fake_espn):
    fake_espn["events"] = [_event("1")]
    fake_espn["summary"] = {"boxscore": {"teams": []}}
    with db_conn() as conn:
        assert service.refresh_games(conn, today=date(2026, 11, 1)) == 0
        fake_espn["summary"] = _summary()
        assert service.refresh_games(conn, today=date(2026, 11, 1)) == 1


def test_page_renders(client):
    resp = client.get("/current_season")
    assert resp.status_code == 200
    assert b"Current Season Statistics" in resp.data


def test_api_empty_before_any_refresh(client):
    data = client.get("/api/current_season_stats").get_json()
    assert data["teams"] == []
    assert data["through"] is None
    assert data["stale"] is True


def test_refresh_route_returns_updated_table(client, fake_espn, monkeypatch):
    monkeypatch.setattr(service, "datetime", _FrozenDatetime)
    fake_espn["events"] = [_event("1")]
    data = client.post("/api/current_season_stats/refresh").get_json()
    assert data["games_added"] == 1
    assert data["stats"]["stale"] is False
    assert data["stats"]["season"] == "2026-27"
    assert data["stats"]["teams"][0]["team"] == "Boston Celtics"


def test_refresh_route_reports_fetch_failure(client, monkeypatch):
    def fail(path, **params):
        raise service.requests.ConnectionError("down")

    monkeypatch.setattr(service, "_fetch_json", fail)
    resp = client.post("/api/current_season_stats/refresh")
    assert resp.status_code == 502
    assert "ESPN" in resp.get_json()["error"]


class _FrozenDatetime(service.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 1, 12, 0, tzinfo=tz)
