# Methodology

Draft. Fill in as the corpus and analysis take shape; this becomes part of the writeup.

## Commitments

- **Bucket by mover rating, not the average.** For a question about White's options, bucket on
  White's rating; for Black's, on Black's. (decisions.md D4)
- **Minimum sample.** No percentage is shown for a band cell under `min_sample` games
  (`config/pipeline.yaml`); show the raw count instead.
- **Separate time controls.** Bullet and rapid are different games at the same rating.

## Sampling frame

**The index** holds 818,532 games: 62,196 from the chess.com sample and 208,171 from the Lichess
sample (both November 2026), and 548,165 from a second Lichess sample (October 2026), all described
below. All are capped per rating bin, so low ratings are over-represented on purpose. Counts in the index are not how common a position is among all games.

Band study (notebook 02): Lichess, November 2026, first 1.5 GB of the monthly dump (about 4.6M
games read). At most 3,000 games were kept per time control and 100-point bin of White's rating,
about 210k games in all.

Second Lichess sample (D17): October 2026, first 3 GB of the monthly dump (9,157,759 games read).
At most 15,000 games were kept per time control and 100-point bin of White's rating below Lichess
1500, and 3,000 above: 548,165 games.

chess.com validation sample (notebook 03): November 2026 games from the public API, by
opponent snowball (`pipeline/collect/chesscom.py`). The walk was seeded with 40 random members
of eight country lists (IE, NZ, PT, SE, CL, ZA, PH, NG; RNG seed 7). Seeds' own games were used
only to find opponents, never kept. Each next player visited was the one whose rating bin was
emptiest. At most 1,500 games were kept per chess.com time class (bullet, blitz, rapid) and
100-point bin of White's rating, from 100 to 1600. All 45 cells filled: 67,500 games from 3,477
players and 3,484 requests. 62,196 passed the parser's filters; most of the rest were
abandoned games.

Development corpus: Lichess, 2013-01. Early Lichess has very few players under 1000, so this
month is for testing the pipeline only. No findings are drawn from it.

## Known limitations

- **Rating scales are not interchangeable.** A Lichess 800 is not a chess.com 800. Ratings are
  converted with a mapping measured on matched skill (decisions.md D13), which is
  rapid-to-rapid and unmeasured above chess.com ~850. chess.com blitz is converted to the rapid
  scale (D12); chess.com bullet is not.
- **Sampling bias.** Players reachable through leaderboards, clubs or country lists are not a
  random sample. The chess.com snowball follows matchmaking, so it over-represents players
  who play many games that month. Country member lists only return the first 10,000 names
  alphabetically, which is why seeds are used only to find opponents.
- **Position sparsity.** Beyond roughly move 10 the tree fans out faster than any sample fills it.
- **Rating is not skill at a position.** Band averages hide opening specialists.
- **Hash collisions.** 64-bit Zobrist keys; expected collisions across the index are well under one
  (decisions.md D2), but not zero.
- **Transpositions are merged.** The index is keyed by position, so games that reach the same
  position by different move orders are counted together. That is intended, but it means the
  "path" to a position is not recoverable from the key alone.
