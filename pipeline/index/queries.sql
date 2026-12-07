-- Exploratory DuckDB queries against the index. Run with the DuckDB CLI or duckdb.sql(...).
-- Paths are relative to the repo root.

CREATE OR REPLACE VIEW positions AS
SELECT * FROM read_parquet('data/index/positions/**/*.parquet', hive_partitioning = true);

CREATE OR REPLACE VIEW games AS
SELECT * FROM read_parquet('data/index/games.parquet');

-- Most common positions, with how many games and the mover's average score.
SELECT position_hash,
       count(*)                      AS games,
       round(avg((result + 1) / 2), 3) AS mover_score
FROM positions
GROUP BY position_hash
ORDER BY games DESC
LIMIT 20;

-- Worked example: 1.e4 e5 2.Bc4 Nc6 3.Qh5 (Black to move).
-- Hash from tests/fixtures/known_hashes.json.
-- Black's replies by band, and Black's score after each.
SELECT band,
       move,
       count(*)                        AS games,
       round(avg((result + 1) / 2), 3) AS black_score
FROM positions
WHERE position_hash = 6924034797061532825
GROUP BY band, move
ORDER BY band, games DESC;

-- Played Here, raw form: games that reached a position, longest continuation first.
SELECT g.white, g.white_rating, g.black, g.black_rating, g.tc_raw, g.result,
       g.total_plies - p.ply AS plies_after
FROM positions p
JOIN games g USING (source, game_id)
WHERE p.position_hash = 6924034797061532825
ORDER BY plies_after DESC
LIMIT 20;
