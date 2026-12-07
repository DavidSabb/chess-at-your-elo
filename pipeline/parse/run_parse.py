"""Parse a PGN file (.pgn or .pgn.zst) into staging Parquet, one file pair per chunk.

    uv run python -m pipeline.parse.run_parse data/raw/lichess_db_standard_rated_2013-01.pgn.zst

Splitting raw text into games is done in the main process (cheap); parsing with python-chess
runs in a process pool (CPU-bound, one worker per core).
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import shutil
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from pathlib import Path
from typing import Iterator, TextIO

import chess.pgn
import pyarrow as pa
import pyarrow.parquet as pq

from pipeline.config import load_config
from pipeline.parse.game_to_rows import POSITION_COLUMNS, SkipGame, parse_game

POSITION_SCHEMA = pa.schema(
    [
        ("position_hash", pa.int64()),
        ("move", pa.int16()),
        ("mover_rating", pa.int16()),
        ("mover_color", pa.int8()),
        ("time_control", pa.int8()),
        ("result", pa.int8()),
        ("game_id", pa.int64()),
        ("source", pa.int8()),
        ("ply", pa.int16()),
    ]
)
assert tuple(POSITION_SCHEMA.names) == POSITION_COLUMNS

GAME_SCHEMA = pa.schema(
    [
        ("game_id", pa.int64()),
        ("source", pa.int8()),
        ("white", pa.string()),
        ("black", pa.string()),
        ("white_rating", pa.int16()),
        ("black_rating", pa.int16()),
        ("time_control", pa.int8()),
        ("tc_raw", pa.string()),
        ("result", pa.int8()),
        ("total_plies", pa.int16()),
        ("utc_date", pa.string()),
    ]
)


def open_pgn(path: Path) -> TextIO:
    if path.suffix == ".zst":
        import zstandard

        raw = open(path, "rb")
        stream = zstandard.ZstdDecompressor().stream_reader(raw)
        return io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def iter_game_texts(f: TextIO) -> Iterator[str]:
    """Split a PGN stream into one string per game, on '[Event ' lines."""
    buf: list[str] = []
    for line in f:
        if line.startswith("[Event ") and buf:
            yield "".join(buf)
            buf = []
        buf.append(line)
    if buf:
        yield "".join(buf)


def parse_chunk(texts: list[str], out_dir: str, chunk_no: int) -> Counter:
    """Worker: parse one chunk of game texts and write positions + games Parquet files."""
    logging.getLogger("chess.pgn").setLevel(logging.CRITICAL)  # illegal moves are counted, not logged
    cfg = load_config()
    stats: Counter = Counter()
    pos_cols: dict[str, list] = {c: [] for c in POSITION_SCHEMA.names}
    game_cols: dict[str, list] = {c: [] for c in GAME_SCHEMA.names}

    for text in texts:
        game = chess.pgn.read_game(io.StringIO(text))
        if game is None:
            stats["skip:empty"] += 1
            continue
        try:
            parsed = parse_game(game, cfg)
        except SkipGame as e:
            stats[f"skip:{e}"] += 1
            continue
        stats["games"] += 1
        stats["rows"] += len(parsed.rows)
        for row in parsed.rows:
            for c in POSITION_SCHEMA.names:
                pos_cols[c].append(row[c])
        for c in GAME_SCHEMA.names:
            game_cols[c].append(parsed.record[c])

    out = Path(out_dir)
    name = f"part-{chunk_no:06d}.parquet"
    pq.write_table(pa.table(pos_cols, schema=POSITION_SCHEMA), out / "positions" / name)
    pq.write_table(pa.table(game_cols, schema=GAME_SCHEMA), out / "games" / name)
    return stats


def _chunks(texts: Iterator[str], size: int, limit: int | None) -> Iterator[list[str]]:
    chunk: list[str] = []
    for n, text in enumerate(texts):
        if limit is not None and n >= limit:
            break
        chunk.append(text)
        if len(chunk) == size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def run(path: Path, limit: int | None = None) -> Counter:
    cfg = load_config()
    stem = path.name.split(".")[0]
    out_dir = cfg.staging_dir / stem
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "positions").mkdir(parents=True)
    (out_dir / "games").mkdir(parents=True)

    workers = cfg.workers or os.cpu_count() or 1
    totals: Counter = Counter()
    started = time.perf_counter()

    with open_pgn(path) as f, ProcessPoolExecutor(max_workers=workers) as pool:
        pending: set[Future] = set()
        for chunk_no, chunk in enumerate(_chunks(iter_game_texts(f), cfg.chunk_games, limit)):
            pending.add(pool.submit(parse_chunk, chunk, str(out_dir), chunk_no))
            if len(pending) >= workers * 2:  # bound memory: don't read the whole file ahead
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for fut in done:
                    totals += fut.result()
                print(f"\r{totals['games']:,} games, {totals['rows']:,} rows", end="", flush=True)
        for fut in pending:
            totals += fut.result()

    elapsed = time.perf_counter() - started
    print(f"\r{totals['games']:,} games, {totals['rows']:,} rows in {elapsed:.1f}s -> {out_dir}")
    for key, n in sorted(totals.items()):
        if key.startswith("skip:"):
            print(f"  {key:<28} {n:,}")
    return totals


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("pgn", type=Path)
    ap.add_argument("--limit", type=int, default=None, help="parse only the first N games")
    args = ap.parse_args()
    run(args.pgn, args.limit)


if __name__ == "__main__":
    main()
