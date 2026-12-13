"""
Service-layer tests — tests/test_services.py
Run with: pytest tests/test_services.py

Covers kyle_service and suggest_service directly, with a focus on cache
invalidation: every write must be reflected in the next computed result.
"""

import json
import sqlite3
from unittest.mock import patch

import pytest

import db as db_module
from db import init_db
import app as app_module
import services.kyle_service as kyle_service


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def client(tmp_path):
    """Fresh temp SQLite DB per test, with db.DB_PATH pointed at it."""
    original_path = db_module.DB_PATH
    db_module.DB_PATH = str(tmp_path / "test_nba.db")
    init_db()
    with app_module.app.test_client() as c:
        yield c
    db_module.DB_PATH = original_path


def _json(response):
    return json.loads(response.data)


def _connect():
    conn = sqlite3.connect(db_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _add_season(conn, year, season_type):
    label = f"{year} {'Regular Season' if season_type == 'regular' else 'Playoffs'}"
    return conn.execute(
        "INSERT INTO seasons (label, season_year, season_type) VALUES (?, ?, ?)",
        (label, year, season_type),
    ).lastrowid


def _add_stats(conn, player_id, season_id, playoff_games=None):
    return conn.execute(
        """
        INSERT INTO player_stats
            (player_id, season_id, minutes, usage_rate, true_shooting_pct,
             assist_rate, turnover_pct, on_court_rating, on_off_diff, bpm, defense,
             playoff_games)
        VALUES (?, ?, 32.0, 25.0, 0.60, 20.0, 12.0, 3.0, 4.0, 2.0, 1.5, ?)
        """,
        (player_id, season_id, playoff_games),
    ).lastrowid


def _select(conn, player_id, season_id):
    conn.execute(
        "INSERT INTO selected_players (player_id, season_id) VALUES (?, ?)",
        (player_id, season_id),
    )


def _by_player(rows):
    return {r["player_id"]: r for r in rows}


# ---------------------------------------------------------------------------
# Cache invalidation — one regression test per stale-cache case
# ---------------------------------------------------------------------------

def test_patch_defense_refreshes_cumulative_and_peaks(client):
    """PATCH /api/stats changing defense must not serve cached ratings."""
    conn = _connect()
    season_id = _add_season(conn, 2010, "regular")
    pids, stats_ids = [], []
    for name in ("Alpha", "Beta"):
        pid = conn.execute("INSERT INTO players (name) VALUES (?)", (name,)).lastrowid
        stats_ids.append(_add_stats(conn, pid, season_id))
        _select(conn, pid, season_id)
        pids.append(pid)
    conn.commit()
    conn.close()

    before_cum  = _by_player(_json(client.get("/api/cumulative_kyle")))
    before_peak = _by_player(_json(client.get("/api/best3year?window=1")))

    resp = client.patch(
        f"/api/stats/{stats_ids[0]}",
        data=json.dumps({"defense": 9.0}),
        content_type="application/json",
    )
    assert resp.status_code == 200

    after_cum  = _by_player(_json(client.get("/api/cumulative_kyle")))
    after_peak = _by_player(_json(client.get("/api/best3year?window=1")))

    assert after_cum[pids[0]]["total_kyle"] != before_cum[pids[0]]["total_kyle"]
    assert after_peak[pids[0]]["best_window_total"] != before_peak[pids[0]]["best_window_total"]


def _seed_watched_playoffs():
    """Two selected players in the 2023 playoffs; focal is best player in 3 of 4 games.

    Returns (focal_id, other_id, game_ids).
    """
    conn = _connect()
    focal_id = conn.execute("INSERT INTO players (name) VALUES ('Focal Player')").lastrowid
    other_id = conn.execute("INSERT INTO players (name) VALUES ('Other Player')").lastrowid
    season_id = _add_season(conn, 2023, "playoffs")
    for pid in (focal_id, other_id):
        _add_stats(conn, pid, season_id, playoff_games=10)
        _select(conn, pid, season_id)

    game_ids = []
    for i in range(4):
        best = focal_id if i < 3 else other_id
        gid = conn.execute(
            """
            INSERT INTO watched_playoff_games
                (home_team, away_team, game_year, round, game_of_round,
                 conference, date_watched, best_player_id)
            VALUES ('AAA', 'BBB', 2023, 'First Round', ?, 'East', '2023-05-01', ?)
            """,
            (i + 1, best),
        ).lastrowid
        for pid in (focal_id, other_id):
            conn.execute(
                "INSERT INTO watched_game_players (game_id, player_id) VALUES (?, ?)",
                (gid, pid),
            )
        game_ids.append(gid)
    conn.commit()
    conn.close()
    return focal_id, other_id, game_ids


def test_edit_watched_game_best_player_refreshes_cumulative_and_peaks(client):
    """PUT /api/watched_games changing best player keeps the game count the same,
    so a count-based cache key would serve stale ratings."""
    focal_id, other_id, game_ids = _seed_watched_playoffs()

    before_cum  = _by_player(_json(client.get("/api/cumulative_kyle")))
    before_peak = _by_player(_json(client.get("/api/best3year?window=1")))

    resp = client.put(
        f"/api/watched_games/{game_ids[0]}",
        data=json.dumps({"best_player_id": other_id}),
        content_type="application/json",
    )
    assert resp.status_code == 200

    after_cum  = _by_player(_json(client.get("/api/cumulative_kyle")))
    after_peak = _by_player(_json(client.get("/api/best3year?window=1")))

    # The other player goes from 1 to 2 best-player games, tying focal.
    assert after_cum != before_cum
    assert after_peak[other_id]["best_window_total"] > before_peak[other_id]["best_window_total"]


def test_select_new_season_for_tracked_player_refreshes_suggest_game(client):
    """Adding a 2027 row for a player already tracked in 2026 leaves the set of
    distinct player ids unchanged, so an id-based cache key would go stale."""
    conn = _connect()
    s2026 = _add_season(conn, 2026, "playoffs")
    s2027 = _add_season(conn, 2027, "playoffs")
    a_id = conn.execute("INSERT INTO players (name) VALUES ('Player A')").lastrowid
    b_id = conn.execute("INSERT INTO players (name) VALUES ('Player B')").lastrowid
    for pid in (a_id, b_id):
        _add_stats(conn, pid, s2026)
        _add_stats(conn, pid, s2027)
    _select(conn, a_id, s2026)
    _select(conn, a_id, s2027)
    _select(conn, b_id, s2026)
    for pid, team, opp in [(a_id, "LAL", "BOS"), (b_id, "BOS", "LAL")]:
        conn.execute(
            """
            INSERT INTO player_game_appearances
                (player_id, season_year, season_type, game_date, team_abbr, opp_abbr, round)
            VALUES (?, 2027, 'playoffs', '2027-04-20', ?, ?, 'First Round')
            """,
            (pid, team, opp),
        )
    conn.commit()
    conn.close()

    with patch("services.suggest_service._ensure_appearances", return_value=False):
        # Player B has one season, so no 2-year peak window yet.
        before = _json(client.get("/api/suggest_game?window=2"))
        assert before["result"] == "none"

        resp = client.post(
            "/api/selected",
            data=json.dumps({"player_id": b_id, "season_id": s2027}),
            content_type="application/json",
        )
        assert resp.status_code == 201

        after = _json(client.get("/api/suggest_game?window=2"))

    assert after["result"] == "found"
    assert {after["player1"]["id"], after["player2"]["id"]} == {a_id, b_id}
    assert after["game"]["year"] == 2027


# ---------------------------------------------------------------------------
# Peak-window selection
# ---------------------------------------------------------------------------

def _fake_season_kyle(ratings):
    """Return a stand-in for _compute_season_kyle that reads ratings[(pid, year)]."""
    def fake(conn, selected_dicts, season_type, season_year):
        return [
            {**d, "kyle_rating": ratings[(d["player_id"], season_year)]}
            for d in selected_dicts
        ]
    return fake


def _seed_single_player_years(years):
    conn = _connect()
    pid = conn.execute("INSERT INTO players (name) VALUES ('Solo')").lastrowid
    for year in years:
        season_id = _add_season(conn, year, "regular")
        _add_stats(conn, pid, season_id)
        _select(conn, pid, season_id)
    conn.commit()
    return conn, pid


def test_peak_window_picks_best_consecutive_run(client):
    conn, pid = _seed_single_player_years([2010, 2011, 2012, 2013, 2014])
    ratings = {(pid, 2010): 1.0, (pid, 2011): 5.0, (pid, 2012): 4.0,
               (pid, 2013): 0.0, (pid, 2014): 6.0}

    with patch.object(kyle_service, "_compute_season_kyle", _fake_season_kyle(ratings)):
        peaks, _ = kyle_service.compute_peak_windows(conn, window=2)
    conn.close()

    assert len(peaks) == 1
    assert peaks[0]["best_start_year"] == 2011
    assert peaks[0]["best_end_year"] == 2012
    assert peaks[0]["best_window_total"] == pytest.approx(9.0)


def test_peak_window_counts_gap_year_as_zero(client):
    conn, pid = _seed_single_player_years([2010, 2012])
    ratings = {(pid, 2010): 3.0, (pid, 2012): 4.0}

    with patch.object(kyle_service, "_compute_season_kyle", _fake_season_kyle(ratings)):
        peaks, _ = kyle_service.compute_peak_windows(conn, window=2)
    conn.close()

    assert peaks[0]["best_start_year"] == 2011
    assert peaks[0]["best_end_year"] == 2012
    assert peaks[0]["best_window_total"] == pytest.approx(4.0)


# ---------------------------------------------------------------------------
# Greatest seasons
# ---------------------------------------------------------------------------

def test_greatest_seasons_lists(client):
    conn = _connect()
    reg_id = _add_season(conn, 2001, "regular")
    po_id = _add_season(conn, 2001, "playoffs")
    a = conn.execute("INSERT INTO players (name) VALUES ('Alpha')").lastrowid
    b = conn.execute("INSERT INTO players (name) VALUES ('Beta')").lastrowid
    for season_id, players in ((reg_id, (a, b)), (po_id, (a,))):
        for pid in players:
            _add_stats(conn, pid, season_id)
            conn.execute(
                "INSERT INTO selected_players (player_id, season_id) VALUES (?, ?)",
                (pid, season_id),
            )
    conn.commit()
    conn.close()
    db_module.bump_data_version()

    data = _json(client.get("/api/greatest_seasons"))

    assert {r["name"] for r in data["regular"]} == {"Alpha", "Beta"}
    assert [r["name"] for r in data["playoffs"]] == ["Alpha"]
    combined = {r["name"]: r for r in data["combined"]}
    alpha, beta = combined["Alpha"], combined["Beta"]
    assert alpha["total_kyle"] == pytest.approx(alpha["regular_kyle"] + alpha["playoffs_kyle"])
    assert beta["playoffs_kyle"] is None
    assert beta["total_kyle"] == beta["regular_kyle"]
    assert len(_json(client.get("/api/greatest_seasons?limit=1"))["combined"]) == 1
