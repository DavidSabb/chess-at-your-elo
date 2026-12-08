# Decisions

Choices that are cheap now and a reparse later. Each entry: what, why, and what would make us revisit it.
Values live in `config/*.yaml` and `pipeline/parse/encode.py`; this file holds the reasons.
Change the code and this file together.

---

## D1 — Move encoding: 15-bit integer (2026-12-07)

```
bits  0–5   from square   (0 = a1 … 63 = h8, python-chess numbering)
bits  6–11  to square
bits 12–14  promotion     0 none, 1 knight, 2 bishop, 3 rook, 4 queen
```

`code = from | (to << 6) | (promo << 12)`. Max value 0x4FFF, fits a signed SMALLINT.

**Why:** two bytes per row instead of a 3–7 byte SAN string, and it is position-independent
(SAN like `Nbd7` needs the board to interpret). Castling is stored as the king's move
(e1→g1), which is how python-chess represents it in standard chess.

**Revisit if:** we ever ingest variants with drops (crazyhouse). We don't plan to.

## D2 — Position key: polyglot Zobrist, stored as signed 64-bit (2026-12-07)

`chess.polyglot.zobrist_hash(board)` returns an unsigned 64-bit int. DuckDB `BIGINT` and MySQL
`BIGINT` are signed, so we store it reinterpreted as two's complement: values ≥ 2^63 become
`h - 2^64`. Same bits, different reading.

**Why:** the proposal's schema says `BIGINT`. Unsigned types exist in both stores but the
TypeScript side (`BigInt.asIntN(64, h)`) and most tooling are simpler with one signed convention.

**Watch out:** polyglot includes the en-passant file **only when an en-passant capture is
actually possible**, not merely when a pawn just moved two squares. The TypeScript hash must
match this exactly. `tests/fixtures/known_hashes.json` is the shared check.

**Collisions:** 64 bits over ~10^8 distinct positions gives a collision probability around
10^-3 across the whole index. Acceptable; noted in methodology.

## D3 — Result encoding: from the mover's perspective, −1 / 0 / 1 (2026-12-07)

`1` = mover won, `0` = draw, `-1` = mover lost. Signed `TINYINT`.

**Why:** a mover's score is `(result + 1) / 2`, so the average score from a position is one
`AVG` away. Games with result `*` (unfinished) are skipped at parse time.

The `games` table stores the result from **White's** perspective with the same −1/0/1 values.

## D4 — Banding: by the mover's rating, half-open intervals, applied at build time (2026-12-07)

- Bucket on the rating of the player **to move** in that position, never the average.
  This is the core methodological fix over the Lichess explorer.
- Intervals are `[lo, hi)`: a rating of exactly 600 is in `600–1200`, not `0–600`.
- The raw `mover_rating` is stored on every row. `band` is computed in `pipeline/index/build.py`
  from `config/bands.yaml`, **not** at parse time. Changing cut points means rebuilding the
  index from staging (minutes), not reparsing PGNs (hours).

- Cut points are on the **chess.com rapid scale** and are converted per source (D10). The values
  themselves come from D11.

**Revisit if:** the band cut-point analysis (notebook 02) says otherwise. That's a config change.

## D5 — Ply cap: 20 positions per game, starting position included (2026-12-07)

A row is the position **before** a move, plus the move played from it. Ply 0 is the starting
position (White to move). We emit plies 0–19, i.e. the first 20 half-moves (10 full moves).

A position with no move played from it (the game ended there, e.g. checkmate) gets **no row**:
there is no move or mover to record. The `games` table records `total_plies`, so "how long
the game lasted after this position" is `total_plies - ply`.

**Revisit if:** Played Here needs positions where games ended (e.g. "games that reached this mate").

## D6 — Time control: Lichess duration formula, 4 categories (2026-12-07)

Estimated duration = `base + 40 × increment` seconds.

| category  | estimated seconds |
|-----------|-------------------|
| bullet    | ≤ 179 (Lichess's ultrabullet folded in) |
| blitz     | 180 – 479 |
| rapid     | 480 – 1499 |
| classical | ≥ 1500 |

Correspondence games (`TimeControl "-"`) are skipped.

**Revisit when:** validating on chess.com data. chess.com draws its own boundaries; check edge
cases such as 10+0, 3+2 and 2+1 against chess.com's labels and map per source if they disagree.

## D7 — Linking back to games: `game_id` + `source` on rows; names in a separate `games` table (2026-12-07)

- Position rows carry `game_id BIGINT` and `source TINYINT` (0 = Lichess, 1 = chess.com).
  `source` is added to the proposal's schema because a decoded Lichess id and a chess.com
  numeric id could collide.
- Lichess game ids are 8-character base-62 strings. They are decoded to an integer
  (62^8 < 2^48), which is reversible, so the URL can be rebuilt at serving time.
- Player names, both ratings, date and `total_plies` live in a `games` table, one row per game.
  Names are stored once per game, not 20 times.

**Why:** Played Here needs names and ratings for each listed game; the raw index does not.
Keeping them separate keeps the index narrow.

## D8 — Games skipped at parse time (2026-12-07)

Skipped, with a counted reason: non-standard variant, custom starting position (`SetUp`/`FEN`),
missing rating, unfinished result (`*`), correspondence, `Termination` of `Abandoned` or
`Rules infraction`, and any game python-chess reports parse errors for.

Time forfeits are **kept**: losing on time is a real outcome at these ratings.

## D9 — Engine evaluation: node limit, never time limit (2026-12-07)

Value in `config/pipeline.yaml` (`engine.nodes`). Time limits give different numbers on
different machines and make results irreproducible. Record the Stockfish version alongside
every evaluation run.

## D10 — Ratings stay on each source's scale; bands use the chess.com rapid scale (2026-12-08)

Every row stores the rating exactly as its source reported it. At build time,
`pipeline/rating_scale.py` converts it to the chess.com rapid scale with a piecewise-linear
mapping (`config/rating_scale.yaml`), and only then is the band assigned.

**Why:** the product's users are on chess.com, but most of the data is Lichess. A Lichess 1000
is roughly a chess.com 650, so using Lichess numbers directly as chess.com bands would put every
game in the wrong band. Converting at build time means a better mapping is a rebuild, not a
reparse.

**Which mapping: lucb3 (2025), not ChessGoals.**
- It covers chess.com rapid 300 and up. ChessGoals has no rows below chess.com blitz 500
  (about rapid 815), so it cannot place the low edges this project cares about.
- It matches players on engine-measured play quality (about 75k 10+0 games), which is what bands
  are meant to separate. ChessGoals is a self-reported survey.
- Where both have data, ChessGoals sits 80–120 chess.com points lower. The edges would shift by
  about that much; notebook 02's conclusions would not change.

Sources: https://lichess.org/@/lucb3/blog/converting-chesscom-to-lichess-ratings-a-new-data-driven-method/Ww3v70WB ·
https://chessgoals.com/rating-comparison/

**Limits:** rapid only, but applied to every time control. Below Lichess 694 (chess.com 300) the
mapping is extrapolated, and Lichess has no ratings under 400 at all.

**Revisit when:** a chess.com sample exists. Validate the mapping on it, and replace it if the
two sources' skill curves don't line up.

## D11 — Bands: 0–400 / 400–700 / 700–1300 / 1300+ on the chess.com scale (2026-12-08)

Replaces 0–600 / 600–1200 / 1200+. Full analysis: `analysis/notebooks/02_band_cutpoints.ipynb`.

**Evidence:** about 210k Lichess games from November 2026, stratified by rating, 13.4M moves.
Three engine-free skill measures were computed per 100-point bin of the mover's rating: blunder
rate (material left en prise), punish rate (material taken when it was hanging) and mate-in-1
found. Fisher–Jenks natural breaks on those measures repeatedly put edges at Lichess 800, 1100
and 1600, which is about chess.com 400, 730 and 1320.

- Play changes fastest at the bottom. The blunder rate falls about 1.5 points per 100 rating
  points below Lichess 1000, against about 0.1 above 1600. The old 0–600 band spanned a halving of
  the blunder rate (15.9% → 6.7%).
- Share of between-bin variation explained: **current bands 0.81, new bands 0.91**, and 0.96 with
  an extra split at chess.com 200.
- Opening move choice drifts with rating but too gradually to place edges: neighbouring bins
  differ only slightly more than random halves of the same bin.

**Why four bands and not five:** fit gains flatten after four, and every extra band splits the
games available per position in Played Here. The likely fifth edge (chess.com ~200) depends on
extrapolating the conversion below its data, so it waits for chess.com data.

**Least certain edge:** 1300. It sits next to Lichess 1500, where new accounts start, which
distorts that bin.

**Revisit when:** chess.com data exists (test the 200 split and the conversion), and again with
Stockfish evaluations in Phase 2 (re-run the breaks on centipawn loss).
