# Plan: team pages and Top-7 standings

## Goal

1. **A team page for each team** (`/team/<abbr>`). It lists the current roster with the stats from the Selected/All Players pages, and has a control for choosing the team's top 7 players.
2. **A Top-7 standings page.** It works like Current Season Statistics, but counts only possessions where all five of the team's players on the floor come from its chosen top 7.

Both use the current regular season only, like the existing Current Season page.

## Data source: ESPN, not NBA.com

I tested both on 2026-12-01.

| Source | Result |
|---|---|
| `cdn.nba.com` (live play-by-play, schedule) | 403 Access Denied (Akamai), with or without browser headers |
| `stats.nba.com` (PlayByPlayV3, LeagueDashLineups) | Timed out |
| ESPN `summary?event=<id>` | Works. Includes full play-by-play. |
| ESPN `teams/<abbr>/roster` | Works. Returns ESPN player IDs and names. |

**Caveat:** the NBA.com tests ran from Claude Code's sandboxed shell, and the permission check blocked a retry outside the sandbox. The app's own stats.nba.com calls last succeeded on 2026-06-14, so NBA.com may still work from the app. You can check with:

    .venv/bin/python -c "from nba_api.stats.endpoints import playbyplayv3; print(len(playbyplayv3.PlayByPlayV3(game_id='0022600300').get_data_frames()[0]))"

**I recommend ESPN either way:**

- **No extra requests.** `refresh_games` already downloads each game's ESPN `summary` for the box score. The play-by-play is in the same response and is currently discarded.
- **Same game IDs.** It uses the IDs already stored in `current_season_games`, so there's no ID mapping between sources.
- **Reliable.** NBA.com blocks scripted clients unpredictably. ESPN has worked for the existing page all season.

What ESPN's play-by-play provides, confirmed on real games:

- Substitution plays (`"X enters the game for Y"`), with `participants` = [player in, player out] as ESPN athlete IDs.
- Running `homeScore`/`awayScore` on every play.
- `shootingPlay`, `pointsAttempted` and `scoringPlay` flags, plus play types (free throws, turnovers, offensive rebounds). These are enough to estimate possessions and 3P/FT luck per stint.
- Starters (`starter: true`) and each player's +/- in the box score.

ESPN doesn't list who starts quarters 2–4, so the parser infers them. A player is on the floor at the start of a quarter if their first event in that quarter is anything other than entering the game.

### Prototype results (needs work before building on it)

I ran a throwaway parser on 14 games from 2026-11-25 and 2026-11-28 and compared each player's reconstructed +/- with ESPN's box-score +/-.

- **13 of 14 games:** a valid five-on-five lineup in every quarter.
- **1 game:** a quarter with six players inferred for one team.
- **+/- mismatches:** 10 of 14 games had players off by 1–2 points (67 player-games in total). Applying substitutions before or after scoring at the same game clock made no difference.
- **Data quirks:** each game has 1–5 plays whose `sequenceNumber` is out of order. Some games have a score correction, where the score goes down.

These errors are small next to a season's total, but they need explaining before stints are trusted. That is Step 1.

## Definitions

- **Top 7.** Up to 7 players chosen per team on its team page, stored by ESPN athlete ID. Changing the selection recalculates the whole season, because the calculation reads stored stints.
- **Top-7 possession.** A possession where all five of the team's players on the floor are in its top 7. The opponent's lineup doesn't matter.
- **Stint.** A stretch of play with no substitutions by either team. Every stint stores both teams' lineups and their scoring and shooting.
- **Possessions per stint.** The existing formula, `FGA + 0.44·FTA − OREB + TOV`, averaged over the two teams and counted from that stint's plays.

## Calculation (Top-7 standings)

For each team, using only its top-7 stints:

| Column | Definition |
|---|---|
| Top-7 Poss | Top-7 possessions, and their share of all the team's possessions |
| PPP / Opp PPP / Diff | As on the current page, over top-7 possessions |
| 3P Luck, FT Luck | As now, using the opponent's shooting during these stints. League 3P% and FT% stay season-wide. |
| Venue | `home edge × (away poss − home poss) / poss`. Weighted by possessions, because top-7 time per game varies. |
| Schedule | Mean of each opponent's **full-team** non-schedule rating (the existing `non_schedule_diff`), weighted by top-7 possessions against that opponent |
| Adj Diff | Diff + 3P Luck + FT Luck + Venue + Schedule |

The page also shows each team's full-team Adj Diff from the existing table, and the difference between the two.

**Small samples.** Some teams will have few top-7 possessions, particularly with injuries. Show the possession count, and grey out rows below a threshold (initially 300 possessions).

## Data model (migration v5 in `db.py`)

```sql
CREATE TABLE current_season_stints (
    game_id        TEXT    NOT NULL REFERENCES current_season_games(game_id),
    stint_no       INTEGER NOT NULL,
    period         INTEGER NOT NULL,
    home_lineup    TEXT    NOT NULL,   -- 5 ESPN athlete IDs, sorted, comma-separated
    away_lineup    TEXT    NOT NULL,
    home_points INTEGER, away_points INTEGER,
    home_fga INTEGER, home_fta INTEGER, home_oreb INTEGER, home_tov INTEGER,
    away_fga INTEGER, away_fta INTEGER, away_oreb INTEGER, away_tov INTEGER,
    home_three_made INTEGER, home_three_att INTEGER, home_ft_made INTEGER, home_ft_att INTEGER,
    away_three_made INTEGER, away_three_att INTEGER, away_ft_made INTEGER, away_ft_att INTEGER,
    PRIMARY KEY (game_id, stint_no)
);

-- Changes to current_season_games:
--   stint_parser_version INTEGER   (NULL means stints not parsed yet)
--   pm_mismatches        INTEGER   (players whose stint +/- differs from ESPN's box score)

CREATE TABLE current_season_roster (
    season_year INTEGER NOT NULL,
    team        TEXT    NOT NULL,     -- ESPN abbreviation, as in TEAM_NAMES
    espn_id     TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    player_id   INTEGER REFERENCES players(id),   -- matched by name; NULL if unmatched
    PRIMARY KEY (season_year, espn_id)
);

CREATE TABLE team_top_players (
    season_year INTEGER NOT NULL,
    team        TEXT    NOT NULL,
    espn_id     TEXT    NOT NULL,
    PRIMARY KEY (season_year, team, espn_id)
);
```

Notes:

- **Volume.** About 30 stints per game gives roughly 37k rows a season. Calculating on each request in Python is fast enough, like the current page.
- **No raw play-by-play stored.** When the parser changes, bump `STINT_PARSER_VERSION`, and the next refresh re-fetches games parsed with an older version. A full season is about 1,230 requests at 0.25 s apart, roughly 10 minutes.
- **`player_id` link.** This connects ESPN players to the K.Y.L.E. tables. Match on normalized names: strip accents, lowercase, drop periods and Jr./Sr./II/III. The top-7 calculation uses `espn_id` only, so an unmatched name affects only the K.Y.L.E. columns on the team page.

## Code changes

### 1. Parser spike (do first, in a script)

`scripts/stint_spike.py`: fetch about 50 games, build stints, and report lineup-size errors and +/- mismatches against the box score. Work through the causes until mismatches are rare and explained:

- Sort by `sequenceNumber`, or keep ESPN's order? Test both.
- Handle score corrections: apply each score change to the lineup on the floor when the correction is recorded.
- Handle technical-foul free throws, ejections, and substitutions logged after the play they belong to.
- Resolve a six-player quarter: when more than five players are inferred, drop the one whose only event is a non-player event such as a technical or delay of game.

**Exit criterion:** at least 95% of games have zero mismatches, and every remaining mismatch is ≤ 2 points. Record what's left in this doc.

### 2. `services/stints.py` (new)

- `build_stints(summary: dict) -> list[dict]`: the spike's logic, as pure functions.
- `pm_mismatches(summary, stints) -> int`: the box-score check, run on every game.

### 3. `services/current_season_service.py`

- In `refresh_games`, pass the `summary` already fetched to `build_stints` and store the stints in the same transaction as the game.
- Also select known games whose `stint_parser_version` is NULL or older than the current version, and re-fetch only their summaries. This also backfills the 303 games already stored.
- `refresh_rosters(conn)`: 30 ESPN roster calls, then fill `current_season_roster` and match `player_id`. Run it from the same refresh, at most once a day.
- Factor `non_schedule_diff` out of `build_table` so the Top-7 table can reuse opponents' full-team ratings.

### 4. `services/top7_service.py` (new)

- `build_top7_table(games, stints, top7_by_team) -> list[dict]`: the columns above.
- `get_team_page(conn, team) -> dict`: roster with K.Y.L.E. fields, the top-7 set, the team's full-team and top-7 rows, and its five most-used top-7 lineups (possessions and net per 100).

**K.Y.L.E. on the team page.** Reuse the All Players calculation: `kyle.calculate_all` on the roster's `player_stats` rows for the current regular season (season 148, "2027 Regular Season"), bounded by that season's Selected set. Move the SQL now inside the `/api/all_players` route into `kyle_service`, so both pages share it.

### 5. Routes (`app.py`) and `docs/api.md`

| Route | Purpose |
|---|---|
| `GET /team/<abbr>` | Team page |
| `GET /top7` | Top-7 standings page |
| `GET /api/team/<abbr>` | Team page data |
| `PUT /api/team/<abbr>/top7` | Body: `{"espn_ids": [...]}`. Rejects more than 7 IDs, or IDs not on the roster. |
| `GET /api/top7_stats` | Top-7 table |

Both pages are fed by the existing refresh: `POST /api/current_season_stats/refresh`.

### 6. Templates

- **`templates/team.html` (new).** Header: full-team and top-7 Adj Diff side by side. Roster table: a Top-7 checkbox (disabled once 7 are checked), Minutes, then the same K.Y.L.E. columns and normalized/raw display as `all_players.html`. Then the top-lineups table. A team with no top 7 saved yet starts with its 7 highest-minute players checked, but nothing is saved until you click **Save**.
- **`templates/top7.html` (new).** Copies the `current_season.html` table layout, with the columns above. Team names link to team pages. A note shows how many games have lineup warnings (`pm_mismatches > 0`).
- **`templates/current_season.html`.** Link team names to `/team/<abbr>`, and add a **Top-7** nav button. Add the nav button to the other pages too.

### 7. README

Add a short section on team pages and the Top-7 standings, including that the data comes from ESPN's play-by-play.

## Tests

- `tests/test_stints.py`: a small hand-built ESPN summary fixture covering:
  - a substitution between free throws
  - a player who plays a whole quarter with no events
  - a score correction
  - a sub logged at the start of a quarter

  Assert the stint lineups, the points, and that `pm_mismatches == 0`.
- `tests/test_top7.py`: three teams with hand-calculated Top-7 Diff, Venue (weighted by possessions) and Schedule. Include a stint with only 4 top-7 players on the floor, to check it's excluded.
- `tests/test_app.py`: `PUT /api/team/<abbr>/top7` rejects 8 IDs and off-roster IDs.
- Existing suite: `.venv/bin/python -m pytest`.

## Build order

1. Parser spike, until the exit criterion is met.
2. Migration v5, `services/stints.py`, and the refresh and backfill changes. Check the stored stints against the box score for every game so far.
3. Rosters, name matching, and the team page with K.Y.L.E. columns and top-7 selection.
4. Top-7 calculation and standings page.
5. Navigation links, README, `docs/api.md`, `docs/database.md`.

Steps 3 and 4 depend only on step 2, so the team page can ship before the standings page.

## Open questions

1. **Schedule adjustment.** Rate opponents on their full-team rating (proposed), or on their own top-7 rating? Full-team is simpler and more stable. Top-7 is more symmetric, but an opponent's top-7 rating rests on fewer possessions.
2. **Traded players.** The roster comes from ESPN's current roster, so a player traded away drops out of the old team's top-7 choices, and earlier stints with that player no longer count. Is that what you want? The alternative is listing everyone who played for the team this season.
3. **Minimum possessions.** Is 300 the right cut-off for greying out a row?
