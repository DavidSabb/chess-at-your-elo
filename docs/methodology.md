# Methodology

Draft. Fill in as the corpus and analysis take shape; this becomes part of the writeup.

## Commitments

- **Bucket by mover rating, not the average.** For a question about White's options, bucket on
  White's rating; for Black's, on Black's. (decisions.md D4)
- **Minimum sample.** No percentage is shown for a band cell under `min_sample` games
  (`config/pipeline.yaml`); show the raw count instead.
- **Separate time controls.** Bullet and rapid are different games at the same rating.

## Sampling frame

_To fill in:_ which source, which months, how players were selected, total games before and
after filtering, skip counts by reason (printed by `run_parse.py`).

Band study (notebook 02): Lichess, November 2026, first 1.5 GB of the monthly dump (about 4.6M
games read). At most 3,000 games were kept per time control and 100-point bin of White's rating,
about 210k games in all.

Development corpus: Lichess, 2013-01. Early Lichess has very few players under 1000, so this
month is for testing the pipeline only. No findings are drawn from it.

## Known limitations

- **Rating scales are not interchangeable.** A Lichess 800 is not a chess.com 800. Ratings are
  converted with the lucb3 mapping (decisions.md D10), which is rapid-only and extrapolated below
  chess.com 300.
- **Sampling bias.** Players reachable through leaderboards, clubs or country lists are not a
  random sample.
- **Position sparsity.** Beyond roughly move 10 the tree fans out faster than any sample fills it.
- **Rating is not skill at a position.** Band averages hide opening specialists.
- **Hash collisions.** 64-bit Zobrist keys; expected collisions across the index are well under one
  (decisions.md D2), but not zero.
- **Transpositions are merged.** The index is keyed by position, so games that reach the same
  position by different move orders are counted together. That is intended, but it means the
  "path" to a position is not recoverable from the key alone.
