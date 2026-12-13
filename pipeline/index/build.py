"""Staging Parquet -> the index: partitioned by time_control and band, sorted by position_hash.

    uv run python -m pipeline.index.build
    uv run python -m pipeline.index.build --corpus lichess_db_standard_rated_2013-01

The corpora come from config/pipeline.yaml (`index.corpora`) unless given with --corpus.

Bands are assigned here from config/bands.yaml (docs/decisions.md D4), after converting each
row's rating to the chess.com scale with config/rating_scale.yaml (D10). Changing cut points or
the conversion needs only this step, not a reparse.
"""

from __future__ import annotations

import argparse
import shutil
import time

import duckdb

from pipeline import rating_scale
from pipeline.config import Config, load_config


def band_case_sql(cfg: Config, column: str = "mover_rating") -> str:
    """CASE expression mapping a chess.com-scale rating expression to band ids, half-open [lo, hi)."""
    column = f"({column})"
    whens = []
    for b in cfg.bands:
        cond = f"{column} >= {b.lo}" if b.hi is None else f"{column} >= {b.lo} AND {column} < {b.hi}"
        whens.append(f"WHEN {cond} THEN {b.id}")
    return f"CAST(CASE {' '.join(whens)} END AS TINYINT)"


def _sources(cfg: Config, corpora: tuple[str, ...], kind: str) -> str:
    """read_parquet(...) over one kind of staging file ('positions' or 'games') for `corpora`."""
    globs = ", ".join(f"'{(cfg.staging_dir / c / kind).as_posix()}/*.parquet'" for c in corpora)
    return f"read_parquet([{globs}])"


def build(cfg: Config | None = None, corpora: tuple[str, ...] | None = None) -> None:
    cfg = cfg or load_config()
    corpora = corpora or cfg.corpora
    # Checked before the old index is deleted.
    missing = [c for c in corpora if not any((cfg.staging_dir / c / "positions").glob("*.parquet"))]
    if missing:
        raise SystemExit(f"not in {cfg.staging_dir}: {', '.join(missing)}. Parse them first (run_parse.py).")
    index = cfg.index_dir
    if index.exists():
        shutil.rmtree(index)
    index.mkdir(parents=True)
    positions_out = (index / "positions").as_posix()
    games_out = (index / "games.parquet").as_posix()

    con = duckdb.connect()
    started = time.perf_counter()

    con.execute(
        f"""
        CREATE TEMP TABLE staged AS
        SELECT *, {band_case_sql(cfg, rating_scale.chesscom_sql("mover_rating", "source", "time_control"))} AS band
        FROM {_sources(cfg, corpora, "positions")}
        """
    )
    # One COPY per partition. DuckDB's PARTITION_BY writes in parallel and does not keep ORDER BY
    # within files, so we write each (time_control, band) file ourselves, sorted.
    # Partition columns live in the directory names (hive layout), not in the file.
    partitions = con.execute("SELECT DISTINCT time_control, band FROM staged ORDER BY ALL").fetchall()
    for tc, band in partitions:
        part_dir = index / "positions" / f"time_control={tc}" / f"band={band}"
        part_dir.mkdir(parents=True)
        con.execute(
            f"""
            COPY (
                SELECT * EXCLUDE (time_control, band) FROM staged
                WHERE time_control = {tc} AND band = {band}
                ORDER BY position_hash
            ) TO '{(part_dir / "data.parquet").as_posix()}' (FORMAT parquet, COMPRESSION zstd)
            """
        )
    con.execute(
        f"""
        COPY (
            SELECT * FROM {_sources(cfg, corpora, "games")}
            ORDER BY source, game_id
        ) TO '{games_out}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    print(f"built index in {time.perf_counter() - started:.1f}s -> {index}")
    print(f"corpora: {', '.join(corpora)}")

    _report(con, positions_out, games_out)


def _report(con: duckdb.DuckDBPyConnection, positions_out: str, games_out: str) -> None:
    pos = f"read_parquet('{positions_out}/**/*.parquet', hive_partitioning = true)"

    n_rows, n_pos = con.execute(f"SELECT count(*), count(DISTINCT position_hash) FROM {pos}").fetchone()
    n_games = con.execute(f"SELECT count(*) FROM read_parquet('{games_out}')").fetchone()[0]
    print(f"{n_games:,} games, {n_rows:,} rows, {n_pos:,} distinct positions")

    # The sort is what makes compression and lookups work (decisions: "sort on write"). Verify it.
    unsorted = con.execute(
        f"""
        SELECT count(*) FROM (
            SELECT position_hash,
                   lag(position_hash) OVER (PARTITION BY filename ORDER BY file_row_number) AS prev
            FROM read_parquet('{positions_out}/**/*.parquet', filename = true, file_row_number = true)
        ) WHERE position_hash < prev
        """
    ).fetchone()[0]
    print(f"files sorted by position_hash: {'yes' if unsorted == 0 else f'NO ({unsorted:,} breaks)'}")

    print("\nrows by time_control x band:")
    for tc, band, n in con.execute(
        f"SELECT time_control, band, count(*) FROM {pos} GROUP BY ALL ORDER BY ALL"
    ).fetchall():
        print(f"  tc={tc} band={band}  {n:>12,}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build the position index from staging.")
    ap.add_argument("--corpus", action="append", help="staging folder to use instead of the configured ones; repeatable")
    args = ap.parse_args()
    build(corpora=tuple(args.corpus) if args.corpus else None)
