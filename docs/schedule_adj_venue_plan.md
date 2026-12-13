# Plan: rate opponents on every adjustment except schedule

## Goal

The **Schedule** column should average each opponent's Diff with every adjustment applied except its own schedule adjustment:

    opponent rating = Diff + 3P Luck + FT Luck + Venue

## Current behaviour

`luck_adjusted_diff` in `services/current_season_service.py` already rates opponents on `Diff + 3P Luck + FT Luck`, not on raw point differential. **Only Venue is missing.** An opponent whose other games were mostly at home currently looks stronger than it is, and one that was mostly on the road looks weaker.

## Calculation

For each game team T played against opponent O:

1. Take O's games, excluding all those against T (as now).
2. Compute Diff, 3P Luck and FT Luck over those games (as now).
3. **New:** compute Venue over the same games: `home edge × (away games − home games) / games`.
4. Add the four values.

T's Schedule value remains the mean of these ratings, counting O once per game played against T.

- **Same games for every part.** Venue uses O's filtered games, not its full-season home/away mix. Otherwise the excluded games against T would still affect O's rating.
- **Neutral-site games** add nothing to the venue numerator but stay in the game count, matching how a team's own Venue works.
- **League-wide inputs** (home edge, 3P% and FT%) still use all games, including those against T.
- **No other games:** O is still treated as league average (0).
- **One pass only.** Opponents' schedules are not adjusted, so nothing is iterated.

## Code changes

All in `services/current_season_service.py`:

1. `_team_game`: add a `venue_sign` field: `0` at a neutral site, otherwise `-1` for the home team and `+1` for the away team.
2. In `build_table`, add a `venue(rows)` helper next to `three_luck` and `ft_luck`:

       home_edge * sum(r["venue_sign"] for r in rows) / len(rows)

3. Rename `luck_adjusted_diff` to `non_schedule_diff` and have it return `ppp_diff + three_luck + ft_luck + venue`.
4. Use `venue(rows)` for the team's own `venue_adj` too, so both come from one formula. `home_counts` and `away_counts` stay for the H/A column.
5. Update the module docstring, which says opponents are rated on their "luck-adjusted PPP diff".

The database, API fields and column layout don't change. Ratings are calculated on each request, so no backfill or re-fetch is needed.

## Wording

- `templates/current_season.html`: change the **Schedule** description to "the mean of the team's opponents' Diff + 3P Luck + FT Luck + Venue, excluding their games against the team."
- `README.md` and `docs/api.md` only say the table is schedule-adjusted, so they need no change.

## Tests

In `tests/test_current_season.py`:

- **Add a test where opponent Venue changes the result.** The existing three-team hand calculation passes under both formulas, because the two opponents' venue values cancel out. The new case should have a non-zero home edge, an opponent with an uneven home/away mix once games against T are excluded, and a hand-calculated `schedule_adj`.
- **Cover exclusion and neutral sites** in that case: include a game between O and T that would change O's venue mix if counted, and a neutral-site game for O.
- Rename `test_adjusted_diff_adds_luck_and_schedule_uses_luck_adjusted_opponents` to match the new definition.
- Run `.venv/bin/python -m pytest tests/test_current_season.py`.

## Expected effect

I ran a temporary patched copy of the calculation against the stored 2026-27 games (296 games through 2026-11-29; home edge +1.37 per 100). All figures are per 100 possessions.

| Measure | Change |
|---|---|
| Mean absolute change in Schedule | 0.04 |
| Largest change in Schedule | 0.14 (Charlotte, −1.32 to −1.18) |
| Teams changing rank | 2: Washington 26th to 25th, LA Clippers 25th to 26th |

The effect is small at this point in the season. This is a consistency fix more than a change to the rankings.
