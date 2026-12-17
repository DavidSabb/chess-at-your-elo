"""Punishment rate: how often players in a band punish an unsound move (docs/decisions.md D15).

    uv run python -m pipeline.metrics.punishment_rate

Needs data/engine/evals/ (pipeline/engine/evaluate.py). Writes data/index/punishment_rate.parquet,
one row per (mistake, band of the player replying, time control).

Evaluations become winning chances in 0..1 from the mover's side. With loss(m) = the chances a move
gives up against the best move in its position:
- a move is a MISTAKE if its loss is at least `punishment.mistake_loss`;
- a reply PUNISHES it if the reply's own loss is at most `punishment.keep` of the mistake's loss, so
  the player keeps most of what they were given. Several replies can punish the same mistake.

Only the immediate reply is judged, not a refutation found a move or two later.

Rows are kept for every (band, time control) of a reply position that has at least `min_sample`
replies in that band over all time controls (D16). A reader pooling fewer time controls must check
the sample again.
"""

from __future__ import annotations

import math

import chess
import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from pipeline.config import Config, load_config
from pipeline.engine.evaluate import evals_dir
from pipeline.engine.select_positions import Target, reply_counts, select
from pipeline.parse import encode

CP_CAP = 1000  # Lichess's cap. A mate counts as this much, so mate and +10 are worth the same.

SCHEMA = pa.schema(
    [
        ("position_hash", pa.int64()),  # before the mistake
        ("fen", pa.string()),
        ("move", pa.int16()),  # the mistake
        ("loss", pa.float32()),
        ("reply_hash", pa.int64()),  # after it; the punisher is to move
        ("best_reply", pa.int16()),
        ("band", pa.int8()),  # the punisher's band
        ("time_control", pa.int8()),
        ("games", pa.int32()),
        ("punished", pa.int32()),
    ]
)


def win_chance(cp: int | None, mate: int | None) -> float:
    """Winning chances in 0..1 for the side to move, using Lichess's published curve."""
    if mate is not None:
        cp = CP_CAP if mate > 0 else -CP_CAP
    cp = max(-CP_CAP, min(CP_CAP, cp))
    return 1 / (1 + math.exp(-0.00368208 * cp))


def move_losses(evals: list[tuple]) -> tuple[dict[int, dict[int, float]], dict[int, int]]:
    """({position: {move: loss}}, {position: best move}) from (hash, move, best_move, cp, mate) rows.

    The best value is the highest over the free search and every single-move search: a move searched
    alone gets more nodes and can turn out better than the free search thought. So loss is never
    negative, and the best move always has loss 0.
    """
    values: dict[int, dict[int, float]] = {}
    for h, move, best, cp, mate in evals:
        m = best if move is None else move
        pos = values.setdefault(h, {})
        pos[m] = max(win_chance(cp, mate), pos.get(m, 0.0))
    best_move = {h: max(v, key=v.get) for h, v in values.items()}
    return {h: {m: v[best_move[h]] - x for m, x in v.items()} for h, v in values.items()}, best_move


def mistake_replies(targets: list[Target], losses: dict[int, dict[int, float]], mistake_loss: float) -> dict[int, str]:
    """{hash: FEN} of every position reached right after a mistake from one of `targets`."""
    out = {}
    for t in targets:
        for move in t.moves:
            if losses.get(t.position_hash, {}).get(move, 0.0) >= mistake_loss:
                board = chess.Board(t.fen)
                board.push(encode.decode_move(move))
                out[encode.position_hash(board)] = board.fen()
    return out


def compute(targets: list[Target], evals: list[tuple], stats: list[tuple], mistake_loss: float,
            keep: float) -> list[dict]:
    """`stats` rows are (position_hash, band, time_control, move, games) for the reply positions."""
    losses, best = move_losses(evals)
    cells: dict[int, dict[tuple[int, int], list[tuple[int, int]]]] = {}
    for h, band, tc, move, games in stats:
        cells.setdefault(h, {}).setdefault((band, tc), []).append((move, games))
    out = []
    for t in targets:
        for move in t.moves:
            loss = losses.get(t.position_hash, {}).get(move)
            if loss is None or loss < mistake_loss:
                continue
            board = chess.Board(t.fen)
            board.push(encode.decode_move(move))
            after = encode.position_hash(board)
            if after not in losses:
                continue  # the reply position is too rare to have been evaluated
            for (band, tc), replies in cells.get(after, {}).items():
                if any(m not in losses[after] for m, _ in replies):
                    continue  # evaluation run incomplete; a partial rate would be wrong
                out.append({
                    "position_hash": t.position_hash, "fen": t.fen, "move": move, "loss": loss,
                    "reply_hash": after, "best_reply": best[after], "band": band, "time_control": tc,
                    "games": sum(g for _, g in replies),
                    "punished": sum(g for m, g in replies if losses[after][m] <= keep * loss),
                })
    return out


def load_evals(con: duckdb.DuckDBPyConnection, cfg: Config) -> tuple[list[tuple], str]:
    """Evaluations at the configured node limit, and the engine's name. Engines are never mixed."""
    src = f"read_parquet('{evals_dir(cfg).as_posix()}/*.parquet')"
    engines = [e for (e,) in con.execute(
        f"SELECT DISTINCT engine FROM {src} WHERE node_limit = ? ORDER BY 1", [cfg.engine_nodes]).fetchall()]
    if len(engines) != 1:
        raise SystemExit(f"expected evaluations from exactly one engine at {cfg.engine_nodes:,} nodes, found {engines}")
    rows = con.execute(
        f"SELECT position_hash, move, best_move, cp, mate FROM {src} WHERE node_limit = ?", [cfg.engine_nodes]
    ).fetchall()
    return rows, engines[0]


def main() -> None:
    cfg = load_config()
    if not any(evals_dir(cfg).glob("*.parquet")):
        raise SystemExit("no evaluations yet: run pipeline.engine.evaluate first")
    index = cfg.index_dir.as_posix()
    positions = f"read_parquet('{index}/positions/**/*.parquet', hive_partitioning = true)"
    con = duckdb.connect()
    targets = select(con, positions, f"read_parquet('{index}/position_stats.parquet')")
    evals, engine = load_evals(con, cfg)
    have = {(h, m) for h, m, *_ in evals}
    missing = sum((t.position_hash, m) not in have for t in targets for m in (None, *t.moves))
    if missing:
        print(f"WARNING: {missing:,} evaluations missing; the affected cells are left out. Rerun evaluate.py.")
    losses, _ = move_losses(evals)
    counts = reply_counts(con, positions, set(mistake_replies(targets, losses, cfg.mistake_loss)), cfg.min_sample)
    rows = compute(targets, evals, counts, cfg.mistake_loss, cfg.punish_keep)
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), cfg.index_dir / "punishment_rate.parquet", compression="zstd")
    print(f"{engine}: {len({(r['position_hash'], r['move']) for r in rows}):,} mistakes, {len(rows):,} cells")


if __name__ == "__main__":
    main()
