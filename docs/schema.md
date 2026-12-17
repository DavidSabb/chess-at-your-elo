# Schema

Encodings referenced below (D1, D2, …) are explained in `decisions.md`.

## Staging (written by `pipeline/parse/run_parse.py`)

`data/staging/<input-stem>/positions/part-NNNNNN.parquet` and
`data/staging/<input-stem>/games/part-NNNNNN.parquet`. One file per worker chunk, unsorted.
Bands are not assigned yet.

## Index: positions (written by `pipeline/index/build.py`)

`data/index/positions/time_control=<id>/band=<id>/*.parquet`, sorted by `position_hash`.

| column        | type     | notes |
|---------------|----------|-------|
| position_hash | BIGINT   | polyglot Zobrist, signed reinterpretation (D2) |
| move          | SMALLINT | from/to/promotion (D1) |
| mover_rating  | SMALLINT | rating of the player to move |
| mover_color   | TINYINT  | 0 white, 1 black |
| time_control  | TINYINT  | 0 bullet, 1 blitz, 2 rapid, 3 classical (D6); partition key |
| result        | TINYINT  | from the mover's perspective: 1 win, 0 draw, −1 loss (D3) |
| game_id       | BIGINT   | decoded source id (D7) |
| source        | TINYINT  | 0 Lichess, 1 chess.com (D7) |
| ply           | SMALLINT | 0 = starting position |
| band          | TINYINT  | from `config/bands.yaml`, after converting `mover_rating` to the chess.com scale (D4, D10, D12, D13); partition key |

## Index: games

`data/index/games.parquet`, sorted by `(source, game_id)`.

| column        | type     | notes |
|---------------|----------|-------|
| game_id       | BIGINT   | |
| source        | TINYINT  | |
| white         | VARCHAR  | username |
| black         | VARCHAR  | username |
| white_rating  | SMALLINT | |
| black_rating  | SMALLINT | |
| time_control  | TINYINT  | |
| tc_raw        | VARCHAR  | e.g. `300+0` |
| result        | TINYINT  | from **White's** perspective (D3) |
| total_plies   | SMALLINT | full game length, not capped |
| utc_date      | VARCHAR  | `YYYY.MM.DD` as in the PGN |

## Index: position stats (written by `pipeline/metrics/empirical_score.py`)

`data/index/position_stats.parquet`, sorted by `(position_hash, band, time_control)`. Only cells
(position, band, time control) with at least `min_sample` games; every move in those cells is kept.
Rebuilding the index deletes this file, so run the script again after a build (D14).

| column        | type     | notes |
|---------------|----------|-------|
| position_hash | BIGINT   | |
| band          | TINYINT  | the mover's band |
| time_control  | TINYINT  | |
| move          | SMALLINT | |
| games         | INTEGER  | games, each counted once |
| wins, draws, losses | INTEGER | from the mover's perspective |

## Engine evaluations (written by `pipeline/engine/evaluate.py`)

`data/engine/evals/part-*.parquet`, one row per search (D15). Kept outside `data/index`, which a build
wipes.

| column        | type     | notes |
|---------------|----------|-------|
| position_hash | BIGINT   | |
| move          | SMALLINT | the move searched; null = free search |
| best_move     | SMALLINT | first move of the engine's line |
| cp            | INTEGER  | from the side to move; null when a mate was found |
| mate          | SMALLINT | moves to mate; positive = the side to move mates |
| depth         | SMALLINT | |
| engine        | VARCHAR  | name and version |
| node_limit    | INTEGER  | |

## Index: punishment rate (written by `pipeline/metrics/punishment_rate.py`)

`data/index/punishment_rate.parquet`, one row per (mistake, punisher's band, time control). Rows exist
for a band when the reply position has at least `min_sample` replies in it over all time controls
(D16); pooling fewer time controls needs the sample checked again.

| column        | type     | notes |
|---------------|----------|-------|
| position_hash, fen | BIGINT, VARCHAR | before the mistake |
| move          | SMALLINT | the mistake |
| loss          | FLOAT    | winning chances given up, 0–1 |
| reply_hash    | BIGINT   | after the mistake |
| best_reply    | SMALLINT | |
| band          | TINYINT  | the punisher's |
| time_control  | TINYINT  | |
| games, punished | INTEGER | replies played, and how many punished |

## Serving (MySQL) — not built yet

See the proposal's `position_stats` table. To be written by `pipeline/export/to_mysql.py`.
