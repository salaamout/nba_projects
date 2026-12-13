# K.Y.L.E. App: New-Season Review

**Date:** October 19, 2026

## Summary

The app is in good shape for the 2027 season: every item in the May tech-debt review is done, and all 148 tests pass in under 2 seconds. The biggest risk is caching. An uncommitted change reverts the last bug fix, and several edits never refresh cached ratings or suggestions.

This review covered `app.py`, `services/`, `scraper.py`, `kyle.py`, `db.py`, `scripts/`, the tests and `docs/`.

| # | Recommendation | Why it matters this season | Effort |
| --- | --- | --- | --- |
| 1 | Fix cache invalidation | Stale ratings and suggestions once 2027 players are added | Medium |
| 2 | Test the service layer | The stale-peak bug reached `main` through this gap | Medium |
| 3 | Remove hard-coded 2026 defaults | Scraper CLI and README still point at last season | Low |
| 4 | Clean up the repo | Unpinned `nba_api` can break a fresh install mid-season | Low |
| 5 | Make backups and errors visible | Backup failures are hidden; the watch log can't be re-scraped | Low |

## 1. Fix cache invalidation

Discard the uncommitted edit to `services/kyle_service.py`, then replace the hand-built cache keys with one data-version counter. The edit exactly reverts commit `6901b54` ("Fix stale peak values") by removing the `player_stats` checksum from `_db_fingerprint`.

Even with that commit restored, cached results go stale in three cases:

| Cache | Key uses | Write that leaves it stale |
| --- | --- | --- |
| Cumulative and peak ratings (`kyle_service`) | Count of watched games | `PUT /api/watched_games/<id>` changing best player, round or players |
| Cumulative and peak ratings (`kyle_service`) | `TOTAL(bpm)`, `TOTAL(minutes)` | `PATCH /api/stats` changing `defense`, a K.Y.L.E. input |
| Suggest game (`suggest_service`) | `DISTINCT player_id`, count of watched games | Adding a player you already track to the 2027 season |

**Proposed fix:** add a module-level generation counter. Every write route and `run_scrape` bumps it, and both caches use it as their key. That replaces three fingerprints, each of which misses something, and saves the extra queries per request.

- [ ] Run `git checkout services/kyle_service.py`
- [ ] Add the generation counter and use it in both caches
- [ ] Add a regression test for each row in the table above

## 2. Test the service layer

Add direct tests for the services, starting with the caching. The 148 tests cover `kyle.py`, `db.py`, scraper helpers and basic route behaviour, but not the most complex logic.

| Test file | Tests | Covers directly |
| --- | --- | --- |
| `test_scraper.py` | 43 | Parsing, retries, team-name mapping |
| `test_filter.py` | 39 | Filter service |
| `test_app.py` | 32 | Route status codes, CRUD, 3 suggest-game cases |
| `test_kyle.py` | 20 | Rating formula |
| `test_db.py` | 14 | Schema and migrations |

Not covered directly: `compute_cumulative`, `compute_best3year`, peak windows, the watch-log leaderboard, `player_service`, and both caches.

Suggested first tests:

- [ ] Changing a stat, then requesting ratings, returns the new value
- [ ] Editing a watched game's best player changes cumulative and peak results
- [ ] Adding a 2027 season row for an existing player changes the suggest-game result
- [ ] Peak-window selection picks the best N-year run for a small fixture

## 3. Remove hard-coded 2026 defaults

Calculate the current season year once, in a shared helper, and use it everywhere a default year appears. NBA season years match the calendar year of the Finals, so the helper returns `today.year + 1` from October onward.

| Location | Current value | Change |
| --- | --- | --- |
| `scraper.py:1580` | `--year` defaults to 2026 | Use the helper |
| `README.md` setup | Says `db.py` seeds a 2026 Regular Season row | Remove; seasons are created in the app |
| `README.md` usage | "scrape the latest 2026 regular season" | Make it year-neutral |
| `templates/index.html:61` | Placeholder "e.g. 2025" | Use the helper's value |

`GET /api/seasons` also sorts by `season_type` alphabetically, so in a year with both rows, playoffs show first and become the default view. Keep that only if it's intended.

> **Open question:** should playoffs or regular season be the default view when a year has both?

## 4. Clean up the repo

Pin dependency versions and archive finished one-off files. Pinning matters most: `nba_api` changes whenever stats.nba.com does, and `requirements.txt` uses `>=`, so a fresh install mid-season could pull a version that breaks.

- [ ] Pin `requirements.txt` to the versions installed now (`==`)
- [ ] Untrack `backfill.log` with `git rm --cached` (`.gitignore` already excludes `*.log`)
- [ ] Delete `query_sas.py` at the root, or move it into `scripts/`
- [ ] Move one-off scripts to `scripts/archive/`: `_check_tables.py`, `_fix_bbref_urls.py`, `repair_fetch_log.py`, `repair_opp_abbr.py`
- [ ] Move the 15 plan docs for built features and `tech_debt_review.md` to `docs/archive/`, leaving `api.md`, `database.md` and `future_work.txt`

## 5. Make backups and errors visible

Make a failed backup show up, and confirm a recent backup exists on Google Drive now. The watch log is entered by hand and can't be scraped again, so it's the one dataset you can't rebuild.

- **Hidden backup failures.** `start.sh` runs `scripts/backup.py 2>/dev/null && true`, which hides every error. If rclone's Google auth has expired, backups may have stopped without notice. `nba.db` was last modified July 2.
- **Raw errors from Update.** `/api/update` returns the exception text straight to the browser.
- **Debug mode.** The app runs with `debug=True`. That's fine for a local tool, but scrape failures should also go to a log file you check during the season.

Action items:

- [ ] Print a clear warning in `start.sh` when the backup fails
- [ ] Run `python scripts/backup.py --check` and confirm the newest copy on Drive
- [ ] Log scrape failures to a file

## Suggested order of work

1. Discard the uncommitted `kyle_service.py` edit. It takes one command and stops the regression from being committed.
2. Check the backup on Drive. It takes minutes and protects the watch log.
3. Fix cache invalidation and write its regression tests together (items 1 and 2).
4. Pin dependencies and update the season defaults before the first scrape of the 2027 season.
5. Clean up the repo whenever convenient.
