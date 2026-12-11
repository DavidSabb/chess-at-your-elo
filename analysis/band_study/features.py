"""Per-move skill signals for the band study, computed without an engine.

    uv run python -m analysis.band_study.features data/samples/lichess_2026-11_sample.pgn
    uv run python -m analysis.band_study.features data/raw/chesscom/chesscom_2026-11_sample.pgn --name band_study_chesscom

For every position in every sampled game:

- threat: the most material the side to move can win with one capture, by static exchange
  evaluation (SEE). Pins, checks given by the exchange and longer tactics are ignored, so this
  is a proxy for "something is hanging", not an evaluation.
- mate-in-one: whether the side to move has a move that mates.

From those, per move:

- net_loss   = threat available to the opponent after the move - material the move captured.
               >= 2 means the mover left at least an exchange's worth of material en prise.
- opp        = threat available to the mover before the move (material they could win).
- took       = SEE of the capture the mover actually played (0 if not a capture).
- mate1_avail / mate1_found.

Also emits opening rows (ply < OPENING_PLIES) in the index's own format, for move-choice
comparisons between rating bins.
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import shutil
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from pathlib import Path

import chess
import chess.pgn
import pyarrow as pa
import pyarrow.parquet as pq

from pipeline.config import ROOT, load_config
from pipeline.parse import encode
from pipeline.parse.game_to_rows import SkipGame, parse_game
from pipeline.parse.run_parse import iter_game_texts

OPENING_PLIES = 16
VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}

MOVE_SCHEMA = pa.schema(
    [
        ("mover_rating", pa.int16()),
        ("opp_rating", pa.int16()),
        ("time_control", pa.int8()),
        ("ply", pa.int16()),
        ("clock", pa.float32()),  # seconds left for the mover before the move; null if unknown
        ("net_loss", pa.int8()),
        ("opp", pa.int8()),
        ("took", pa.int8()),
        ("mate1_avail", pa.bool_()),
        ("mate1_found", pa.bool_()),
    ]
)
GAME_SCHEMA = pa.schema(
    [
        ("white_rating", pa.int16()),
        ("black_rating", pa.int16()),
        ("time_control", pa.int8()),
        ("result", pa.int8()),  # White's perspective
        ("termination", pa.string()),
        ("plies", pa.int16()),
        ("ended_in_mate", pa.bool_()),
    ]
)
OPENING_SCHEMA = pa.schema(
    [
        ("position_hash", pa.int64()),
        ("move", pa.int16()),
        ("mover_rating", pa.int16()),
        ("time_control", pa.int8()),
        ("ply", pa.int16()),
    ]
)


def see(board: chess.Board, move: chess.Move) -> int:
    """Static exchange evaluation of a capture, from the capturing side's point of view."""
    to = move.to_square
    if board.is_en_passant(move):
        captured_val = VALUE[chess.PAWN]
        occupied = board.occupied ^ chess.BB_SQUARES[move.from_square] ^ chess.BB_SQUARES[to ^ 8]
    else:
        captured_val = VALUE[board.piece_type_at(to)]
        occupied = board.occupied ^ chess.BB_SQUARES[move.from_square]
    on_square = VALUE[move.promotion] if move.promotion else VALUE[board.piece_type_at(move.from_square)]

    gains = [captured_val]
    side = not board.turn
    while True:
        attackers = board.attackers_mask(side, to, occupied) & occupied
        if not attackers:
            break
        for pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN, chess.KING):
            bb = attackers & board.pieces_mask(pt, side)
            if bb:
                sq = chess.lsb(bb)
                break
        gains.append(on_square - gains[-1])
        on_square = VALUE[pt]
        occupied ^= chess.BB_SQUARES[sq]
        side = not side
    while len(gains) > 1:  # each side may stop capturing when continuing loses
        last = gains.pop()
        gains[-1] = -max(-gains[-1], last)
    return gains[0]


def threat(board: chess.Board) -> int:
    """Most material the side to move can win with one capture (0 if none)."""
    best = 0
    for m in board.generate_legal_captures():
        g = see(board, m)
        if g > best:
            best = g
    return best


def mate_in_one(board: chess.Board) -> set[chess.Move]:
    mates = set()
    for m in board.legal_moves:
        if board.gives_check(m):
            board.push(m)
            if board.is_checkmate():
                mates.add(m)
            board.pop()
    return mates


def _clip8(x: int) -> int:
    return max(-127, min(127, x))


def analyse_game(game: chess.pgn.Game, cfg, moves: dict, openings: dict) -> dict | None:
    try:
        parsed = parse_game(game, cfg)  # same filters and encodings as the pipeline
    except SkipGame:
        return None
    rec = parsed.record
    for r in parsed.rows:
        if r["ply"] < OPENING_PLIES:
            for c in OPENING_SCHEMA.names:
                openings[c].append(r[c])

    ratings = (rec["white_rating"], rec["black_rating"])
    board = game.board()
    node = game
    threats = [threat(board)]
    mates = [mate_in_one(board)]
    per_ply = []
    while node.variations:
        child = node.variations[0]
        m = child.move
        mover = 0 if board.turn == chess.WHITE else 1
        captured = 0
        if board.is_capture(m):
            captured = VALUE[chess.PAWN] if board.is_en_passant(m) else VALUE[board.piece_type_at(m.to_square)]
        took = see(board, m) if board.is_capture(m) else 0
        clock = child.clock()  # remaining after the move; close enough to "before" for filtering
        per_ply.append((mover, captured, took, m, clock))
        board.push(m)
        threats.append(threat(board) if not board.is_game_over() else 0)
        mates.append(mate_in_one(board) if not board.is_game_over() else set())
        node = child

    for ply, (mover, captured, took, m, clock) in enumerate(per_ply):
        moves["mover_rating"].append(ratings[mover])
        moves["opp_rating"].append(ratings[1 - mover])
        moves["time_control"].append(rec["time_control"])
        moves["ply"].append(ply)
        moves["clock"].append(clock)
        moves["net_loss"].append(_clip8(threats[ply + 1] - captured))
        moves["opp"].append(_clip8(threats[ply]))
        moves["took"].append(_clip8(took))
        moves["mate1_avail"].append(bool(mates[ply]))
        moves["mate1_found"].append(m in mates[ply])

    return {
        "white_rating": ratings[0],
        "black_rating": ratings[1],
        "time_control": rec["time_control"],
        "result": rec["result"],
        "termination": game.headers.get("Termination", ""),
        "plies": len(per_ply),
        "ended_in_mate": board.is_checkmate(),
    }


def analyse_chunk(texts: list[str], out_dir: str, chunk_no: int) -> Counter:
    logging.getLogger("chess.pgn").setLevel(logging.CRITICAL)
    cfg = load_config()
    moves = {c: [] for c in MOVE_SCHEMA.names}
    openings = {c: [] for c in OPENING_SCHEMA.names}
    games = {c: [] for c in GAME_SCHEMA.names}
    stats: Counter = Counter()
    for text in texts:
        game = chess.pgn.read_game(io.StringIO(text))
        rec = analyse_game(game, cfg, moves, openings) if game is not None else None
        if rec is None:
            stats["skipped"] += 1
            continue
        stats["games"] += 1
        for c in GAME_SCHEMA.names:
            games[c].append(rec[c])
    out = Path(out_dir)
    name = f"part-{chunk_no:05d}.parquet"
    pq.write_table(pa.table(moves, schema=MOVE_SCHEMA), out / "moves" / name)
    pq.write_table(pa.table(openings, schema=OPENING_SCHEMA), out / "openings" / name)
    pq.write_table(pa.table(games, schema=GAME_SCHEMA), out / "games" / name)
    return stats


def run(pgn: Path, name: str = "band_study", chunk: int = 500) -> Path:
    out_dir = ROOT / "data" / "samples" / name
    if out_dir.exists():
        shutil.rmtree(out_dir)
    for sub in ("moves", "openings", "games"):
        (out_dir / sub).mkdir(parents=True)

    workers = os.cpu_count() or 1
    totals: Counter = Counter()
    started = time.perf_counter()
    with open(pgn, encoding="utf-8") as f, ProcessPoolExecutor(workers) as pool:
        pending, buf, n = set(), [], 0
        for text in iter_game_texts(f):
            buf.append(text)
            if len(buf) == chunk:
                pending.add(pool.submit(analyse_chunk, buf, str(out_dir), n))
                buf, n = [], n + 1
                if len(pending) >= workers * 2:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for d in done:
                        totals += d.result()
                    rate = totals["games"] / (time.perf_counter() - started)
                    print(f"\r{totals['games']:,} games ({rate:,.0f}/s)", end="", flush=True)
        if buf:
            pending.add(pool.submit(analyse_chunk, buf, str(out_dir), n))
        for d in pending:
            totals += d.result()
    print(f"\r{totals['games']:,} games, {totals['skipped']:,} skipped in {time.perf_counter() - started:.0f}s -> {out_dir}")
    return out_dir


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Per-move skill signals for the band study.")
    ap.add_argument("pgn", type=Path)
    ap.add_argument("--name", default="band_study", help="output folder under data/samples/")
    args = ap.parse_args()
    run(args.pgn, args.name)
