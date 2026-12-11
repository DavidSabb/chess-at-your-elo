# Data sources: why chess.com data is needed

Lichess cannot cover the core audience on its own.

- **Lichess's rating floor is 400**, which converts to about **chess.com 300**.
- **A chess.com 600 is only about Lichess 980**, a level under 20% of Lichess players are at.

## Plan

- **Lichess** is fine for developing and checking methods from chess.com ~600 upwards.
- **The bottom band (chess.com under ~600) can only come from chess.com games.** That needs a sampler for the chess.com API (`pipeline/collect/chesscom.py`): pick players across low ratings, pull their monthly archives, and document how they were chosen (the sampling frame). **Done: 67,500 games from November 2026, chess.com 100–1600. See `03_chesscom_validation.ipynb` and docs/methodology.md.**
- **Store ratings on each site's own scale** and convert to chess.com bands with a stated mapping. The two published conversions disagree by about 70 points around chess.com 1000, so pick one and record why in `docs/decisions.md`. **Done: first lucb3 (D10), then replaced by a mapping measured on the chess.com sample (D13).** The band
  study that uses it is `02_band_cutpoints.ipynb`.

## Reference numbers

Lichess rating distribution: share of active players below each rating, from the official distribution pages, scraped 2026-12-08 (https://lichess.org/stat/rating/distribution/blitz, `/rapid`, `/bullet`):

| Lichess rating | Blitz | Rapid | Bullet |
|---|---|---|---|
| 600 | 1.0% | 1.8% | 0.6% |
| 800 | 4.9% | 7.4% | 3.7% |
| 1000 | 14.8% | 19.3% | 13.0% |
| 1200 | 30.1% | 36.8% | 27.9% |

The two published chess.com rapid → Lichess rapid conversions:

| chess.com rapid | lucb3 (engine-precision matching, ~75k 10+0 games) | ChessGoals (self-reported survey) |
|---|---|---|
| 300 | 694 | no data below chess.com blitz 500 |
| 600 | 979 | no data below chess.com blitz 500 |
| 800 | 1165 | ~1290 (at chess.com rapid 815) |
| 1000 | 1352 | ~1425 (at chess.com rapid 995) |
| 1200 | 1518 | ~1575 (interpolated) |

Sources:

- lucb3, *Converting chess.com to Lichess ratings: a new data-driven method*, 21 Apr 2025: https://lichess.org/@/lucb3/blog/converting-chesscom-to-lichess-ratings-a-new-data-driven-method/Ww3v70WB
- ChessGoals rating comparison, updated July 2026: https://chessgoals.com/rating-comparison/
