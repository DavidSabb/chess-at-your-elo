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

chess.com writes `TimeControl` without a `+` when there is no increment (`"600"`), so a missing
increment counts as 0. Correspondence is skipped: `"-"` on Lichess, `"1/86400"` (days per move)
for chess.com daily games, and any base of 0 or less.

**Revisit when:** validating on chess.com data. chess.com draws its own boundaries; check edge
cases such as 10+0, 3+2 and 2+1 against chess.com's labels and map per source if they disagree.

## D7 — Linking back to games: `game_id` + `source` on rows; names in a separate `games` table (2026-12-07)

- Position rows carry `game_id BIGINT` and `source TINYINT` (0 = Lichess, 1 = chess.com).
  `source` is added to the proposal's schema because a decoded Lichess id and a chess.com
  numeric id could collide.
- Lichess game ids are 8-character base-62 strings. They are decoded to an integer
  (62^8 < 2^48), which is reversible, so the URL can be rebuilt at serving time.
- chess.com live games have numeric ids. Their PGN `Link` header now carries a UUID, so the
  chess.com sampler rewrites `Link` to the numeric game url before saving
  (`pipeline/collect/chesscom.py`); the parser reads the id from there. The source is read from
  `Site` (`lichess.org/...` or `Chess.com`); any other site is skipped as `unknown_source`.
- Player names, both ratings, date and `total_plies` live in a `games` table, one row per game.
  Names are stored once per game, not 20 times.

**Why:** Played Here needs names and ratings for each listed game; the raw index does not.
Keeping them separate keeps the index narrow.

## D8 — Games skipped at parse time (2026-12-07)

Skipped, with a counted reason: non-standard variant, custom starting position (`SetUp`/`FEN`),
missing rating, unfinished result (`*`), correspondence, unknown source, a `Termination` that
contains `Abandoned` or `Rules infraction` (case-insensitive substring, so chess.com's
"X won - game abandoned" also matches), and any game python-chess reports parse errors for.

Time forfeits are **kept**: losing on time is a real outcome at these ratings.

## D9 — Engine evaluation: node limit, never time limit (2026-12-07)

Value in `config/pipeline.yaml` (`engine.nodes`). Time limits give different numbers on
different machines and make results irreproducible. Record the Stockfish version alongside
every evaluation run.

## D10 — Ratings stay on each source's scale; bands use the chess.com rapid scale (2026-12-08)

> **Mapping superseded by D13 (2026-12-11).** The principle (store as reported, convert at
> build time) stands; the lucb3 anchors were replaced by measured ones.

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

**Checked 2026-12-11 (notebook 03): the curves don't line up.** On a 67,500-game chess.com
sample, lucb3 places Lichess players ~40 chess.com points too high at chess.com 350 and ~150–180
too high at 550–850. Above ~900 the check isn't possible, because both skill curves are flat.
Replaced, see D13.

## D11 — Bands: 0–400 / 400–700 / 700–1300 / 1300+ on the chess.com scale (2026-12-08)

> **Superseded by D13 (2026-12-11).** Kept for the record.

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

## D12 — chess.com blitz is converted to the chess.com rapid scale (2026-12-11)

chess.com keeps a separate rating per time class, and the same number means different play:
in notebook 03 a blitz player blunders like a rapid player ~65–135 points higher at blitz
150–450, and ~260–300 higher at blitz 550–950. The gap closes towards blitz 1500.
`config/rating_scale.yaml` now allows anchors per (source, time control), and chess.com blitz
gets its own mapping, smoothed through the measured points and rejoining identity at 3000.
The index build passes `time_control` to the conversion.

- **Bullet stays as-is.** Its skill curve is flat from bullet ~700, so the equal-skill match
  swings ±200 points and isn't usable.
- **The time control used is this project's category (D6), not chess.com's label.** In a cache of
  1.1M chess.com games they disagree on 0.2%: 30-minute+ games (chess.com rapid, here classical;
  their rapid rating is the target scale, so no harm) and 5+5 (chess.com blitz, here rapid;
  0.03% of games, converted as rapid).

**Cross-check:** ChessGoals' survey puts blitz 500 at rapid ~815, against ~710 here.

## D13 — Measured Lichess mapping; bands 0–200 / 200–500 / 500–900 / 900+ (2026-12-11)

Replaces D10's lucb3 anchors and D11's bands. Full analysis:
`analysis/notebooks/03_chesscom_validation.ipynb`.

**Mapping.** For each chess.com rapid bin from 100 to 799, the Lichess rapid rating where players
blunder, and take hanging material, at the same rate. The two measures were averaged and rounded
to 10. Anchors (Lichess → chess.com): 490→150, 660→250, 820→350, 970→450, 1090→550, 1200→650,
1310→750, then a straight line to 2500→2500, lucb3's statement that the scales meet there.
- lucb3 placed Lichess players ~40 chess.com points too high at 350 and ~150–180 too high at
  550–850. A Lichess 1200 is now chess.com 650 rather than ~835.
- The direction agrees with ChessGoals' survey.
- Above chess.com ~850 nothing could be measured, because both skill curves are flat. The last
  segment is an assumption.

**Bands.** Natural breaks on chess.com rapid games alone (100–1600) put edges at 200 / 500 / 900
for four bands:

| bands | GVF, chess.com rapid (notebook 03) | GVF, Lichess blitz+rapid (notebook 02 sample) |
|---|---|---|
| D11: 400 / 700 / 1300 | 0.88 | 0.91 (lucb3) |
| **D13: 200 / 500 / 900** | **0.94** | 0.91 (new mapping) |

- **200** is now measured, not extrapolated. Below it, players blunder on 14.8% of moves against
  11.9% at 200–299, and find a mate in one 28% of the time against 38%.
- **500 and 900** are where D11's Lichess edges (Lichess 1100 and ~1400–1600) land under the
  corrected mapping.
- Read through the new mapping, D11's own Lichess evidence fits the new bands as well as it fit
  the old ones.

**Limits:**
- The chess.com sample is snowball-drawn through matchmaking.
- It covers chess.com 100–1600 only.
- The measures are engine-free proxies.
- The 900+ band is wide (Lichess ~1410 to the top). That suits the product, whose users are
  under 1200, but it means 900+ is "everyone stronger", not a peer group.

**Revisit when:** Stockfish evaluations exist (Phase 2). Redo the matching and the breaks on
centipawn loss, and test the top of the mapping above chess.com 850.

## D14 — Empirical score and position lookup (2026-12-12)

Code: `pipeline/metrics/empirical_score.py`, `pipeline/index/lookup.py`.

- **Score** = (wins + half the draws) / games, from the side to move, in the mover's band.
- **One count per game.** If a position repeats within a game, only the first visit counts.
- **Intervals** are 95% Wilson. They treat the score as a win rate, so they are slightly wide when
  there are draws.
- **Minimum sample** applies to every rate shown, for the position and for each move. Below it, only
  the count is shown.
- **Baseline.** A position's score is shown next to that side's score over all games in the band.
  The samples are stratified on White's rating, so the baseline is not always near 50% (Black at
  0–200 scores 42%).
- **Fallback.** If no game in the band reached the position, the lookup walks back to the nearest
  ancestor with at least one game and reports how many plies back it is. A position with a few
  games is not skipped: its games are listed, without a rate. This needs the move list, not only a
  FEN. Positions past the 20-ply cap (D5) always fall back.
- **Game order:** longest continuation after the position first, as in the proposal.
- **Corpora are listed in `config/pipeline.yaml`** (`index.corpora`). The build used to take
  everything in staging, which mixed the 2013 development month into results.

`data/index/position_stats.parquet` holds the same numbers precomputed, for cells that meet the
minimum sample. It has the columns of the proposal's MySQL table, except `engine_cp`.

## D15 — Punishment rate: what is evaluated and what counts (2026-12-13)

Code: `pipeline/engine/select_positions.py`, `pipeline/engine/evaluate.py`,
`pipeline/metrics/punishment_rate.py`. Thresholds are in `config/pipeline.yaml` (`punishment`).
They were set before any engine results were seen.

- **Positions:** those with at least `min_sample` games in some band and time control. All moves
  played from them are evaluated, however rare, so no player's reply is left unclassified.
- **Searches:** one free search per position and one per played move, each with the D9 node limit,
  one thread and an empty hash table. Results are stored with the engine name and node limit, and
  the metric refuses to mix engines.
- **Scale:** centipawns become winning chances (0–1) with Lichess's curve, capped at ±1000, with mate
  counted as the cap. A pawn matters less when the game is already decided.
- **Mistake:** a move that gives up at least 0.10 against the best move.
- **Punished:** the reply gives back at most half of that. More than one reply can punish a mistake.
- **Band:** the punisher's, because they are the player to move (D4).

**Simplification:** only the immediate reply is judged. The proposal allows two or three moves;
a refutation found later is counted here as a miss, so rates are on the low side.

**First run (2026-12-14, notebook 05):** Stockfish 19, 30,561 searches. Only 140 of 6,694
mistakes (2%) can be rated, and 5 of 1,171 blunders, because the position after a mistake rarely
has `min_sample` games in a cell. On the same 34 mistakes, 900+ punishes 12 points more often than
200–500 (95% interval +8 to +17). With `mistake_loss` 0.05–0.15 and `keep` 0.25–0.75 that gap
stays at +10 to +14: the thresholds shift the levels, not the ordering. Thresholds kept as set.

**Revisit when:** the sample grows. Coverage was the first problem; see D16.

## D16 — Punishment rate: evaluate replies to mistakes, pool time controls (2026-12-17)

Code: `select_replies` and `reply_counts` in `pipeline/engine/select_positions.py`; `evaluate.py`
runs them as a second pass; `pipeline/metrics/punishment_rate.py`.

**Problem (D15 first run):** a rate needs the position right after a mistake to be evaluated, and
only positions in position_stats were, which need `min_sample` games in one band *and* one time
control. 98% of mistakes, and nearly all blunders, had no rate.

- **Reply positions:** after the first pass, every position reached right after a mistake is
  evaluated, with every move played from it, if it has at least `min_sample` replies in some band.
  Rarer ones are skipped: they could never be shown.
- **Sample:** counted per band over all time controls, games counted once per position (first
  visit). The table still has a row per time control, so a reader that pools fewer time controls
  must check `min_sample` again.

**Result:** 1,195 more searches (31,756 in all). Rated mistakes 140 → 296, blunders 5 → 15, and
3...Nf6?? after 3.Qh5 is rated for 200–500. On the 101 mistakes seen in 200–500, 500–900 and 900+,
900+ punishes 11 points more often than 200–500 (+8 to +13); the gap is +10 to +16 over the
threshold grid. 0–200 now separates: +17 points below 900+ on 26 mistakes (notebook 05).

**Revisit when:** the sample grows. Coverage is now limited by games, not by the engine run.

## D17 — A second Lichess month, weighted to low ratings (2026-12-17)

Code: `analysis/band_study/sample.py` (`--low-per-bin`, `--low-below`); corpus listed in
`config/pipeline.yaml` (`index.corpora`).

**Problem:** D16 left coverage limited by games. In the November Lichess sample nearly every
(time control, 100-point bin) had hit its cap of 3,000, so reading further into the same month
would have added little at the ratings that matter.

- **Month:** October 2026, the first 3 GB of the compressed dump (9,157,759 games read). A
  different month, so no game repeats the November sample.
- **Caps:** 15,000 games per (time control, White's 100-point bin) below Lichess 1500, about
  chess.com 900 by D13, where the product's users are; 3,000 above, as before.
- **Kept:** 548,165 games. The index is now 818,532 games and 15.9M position rows; 5,553
  positions reach `min_sample` in some cell, up from 2,242.

Low ratings are over-represented even more than before. Counts in the index still say nothing
about how common a position is among all games.

**Revisit when:** the Stockfish run on the new common positions is in (notebook 05 rerun), or
coverage at the depth users need is measured against more data.
