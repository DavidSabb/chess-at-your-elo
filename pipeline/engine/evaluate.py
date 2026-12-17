"""Evaluate common positions and the moves played from them with Stockfish (decisions.md D9, D15).

    uv run python -m pipeline.engine.evaluate --engine path/to/stockfish.exe

Two passes: the common positions, then the positions right after a mistake made from them that
have enough replies to rate (select_positions.select_replies). For each position: one free search (the best move), then one search restricted to each move
people played. Every search gets the same node limit, one thread and an empty hash table, so a
result does not depend on the order of the work or on the machine.

Results go to data/engine/evals/ in parts as the run goes. A rerun skips whatever is already
there for the same engine and node limit, so it can be stopped and resumed. The engine path can
also come from the STOCKFISH environment variable.
"""

from __future__ import annotations

import argparse
import os
import queue
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import chess
import chess.engine
import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from pipeline.config import Config, load_config
from pipeline.engine.select_positions import Target, select, select_replies
from pipeline.parse import encode

HASH_MB = 64
PART_ROWS = 1000

EVAL_SCHEMA = pa.schema(
    [
        ("position_hash", pa.int64()),
        ("move", pa.int16()),  # null = free search over all moves
        ("best_move", pa.int16()),
        ("cp", pa.int32()),  # from the side to move; null when a mate was found
        ("mate", pa.int16()),  # moves to mate; positive = the side to move mates
        ("depth", pa.int16()),
        ("engine", pa.string()),
        ("node_limit", pa.int32()),
    ]
)


def evals_dir(cfg: Config) -> Path:
    return cfg.engine_dir / "evals"


def evaluate_one(engine: chess.engine.SimpleEngine, fen: str, move: int | None, nodes: int) -> dict:
    """One search. `game=object()` makes python-chess send ucinewgame, which clears the hash."""
    board = chess.Board(fen)
    roots = None if move is None else [encode.decode_move(move)]
    info = engine.analyse(board, chess.engine.Limit(nodes=nodes), root_moves=roots, game=object())
    score = info["score"].relative
    return {
        "move": move,
        "best_move": encode.encode_move(info["pv"][0]),
        "cp": score.score(),
        "mate": score.mate(),
        "depth": info.get("depth"),
    }


def _done(out: Path, engine: str, nodes: int) -> set[tuple[int, int | None]]:
    if not any(out.glob("*.parquet")):
        return set()
    return set(
        duckdb.connect().execute(
            f"SELECT position_hash, move FROM read_parquet('{out.as_posix()}/*.parquet') WHERE engine = ? AND node_limit = ?",
            [engine, nodes],
        ).fetchall()
    )


def run(targets: list[Target], command: list[str], out: Path, nodes: int, workers: int) -> int:
    """Evaluate everything in `targets` not already in `out`. Returns the number of searches run."""
    out.mkdir(parents=True, exist_ok=True)
    engines: queue.SimpleQueue = queue.SimpleQueue()
    opened = []
    try:
        for _ in range(workers):
            e = chess.engine.SimpleEngine.popen_uci(command)
            opened.append(e)
            e.configure({k: v for k, v in {"Threads": 1, "Hash": HASH_MB}.items() if k in e.options})
            engines.put(e)
        name = opened[0].id["name"]
        done = _done(out, name, nodes)
        jobs = [
            (t.position_hash, t.fen, m)
            for t in targets for m in (None, *t.moves) if (t.position_hash, m) not in done
        ]
        print(f"{name}, {nodes:,} nodes: {len(jobs):,} searches to run, {len(done):,} already done")

        def work(job):
            h, fen, move = job
            e = engines.get()
            try:
                return {"position_hash": h, "engine": name, "node_limit": nodes, **evaluate_one(e, fen, move, nodes)}
            finally:
                engines.put(e)

        rows: list[dict] = []

        def flush() -> None:
            if rows:
                part = out / f"part-{time.time_ns()}.parquet"
                tmp = part.with_suffix(".tmp")  # a killed run must not leave a half-written part
                pq.write_table(pa.Table.from_pylist(rows, schema=EVAL_SCHEMA), tmp, compression="zstd")
                tmp.replace(part)
                rows.clear()

        started = time.perf_counter()
        with ThreadPoolExecutor(workers) as pool:
            futures = [pool.submit(work, j) for j in jobs]
            try:
                for n, f in enumerate(as_completed(futures), start=1):
                    rows.append(f.result())
                    if len(rows) >= PART_ROWS:
                        flush()
                        rate = n / (time.perf_counter() - started)
                        print(f"{n:,}/{len(jobs):,}  {rate:.1f}/s  {(len(jobs) - n) / rate / 60:.0f} min left", flush=True)
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            finally:
                flush()
        return len(jobs)
    finally:
        for e in opened:
            try:
                e.quit()
            except chess.engine.EngineError:
                pass


def main() -> None:
    cfg = load_config()
    ap = argparse.ArgumentParser(description="Evaluate common positions with Stockfish.")
    ap.add_argument("--engine", default=os.environ.get("STOCKFISH") or shutil.which("stockfish"))
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--limit", type=int, help="only the first N positions, for a trial run")
    args = ap.parse_args()
    if not args.engine:
        ap.error("no Stockfish found: pass --engine or set STOCKFISH")
    from pipeline.metrics.punishment_rate import load_evals, mistake_replies, move_losses  # imports this module

    index = cfg.index_dir.as_posix()
    positions = f"read_parquet('{index}/positions/**/*.parquet', hive_partitioning = true)"
    con = duckdb.connect()
    targets = select(con, positions, f"read_parquet('{index}/position_stats.parquet')")[: args.limit]
    out = evals_dir(cfg)
    run(targets, [args.engine], out, cfg.engine_nodes, args.workers)

    losses, _ = move_losses(load_evals(con, cfg)[0])
    replies = select_replies(con, positions, mistake_replies(targets, losses, cfg.mistake_loss), cfg.min_sample)
    print(f"positions after a mistake with enough replies: {len(replies):,}")
    run(replies, [args.engine], out, cfg.engine_nodes, args.workers)


if __name__ == "__main__":
    main()
