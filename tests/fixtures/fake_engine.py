"""A tiny UCI engine for tests: mate in one, else material after the opponent's best capture."""

import sys

import chess

VALUE = {chess.PAWN: 100, chess.KNIGHT: 300, chess.BISHOP: 300, chess.ROOK: 500, chess.QUEEN: 900, chess.KING: 0}


def material(board, color):
    return sum(VALUE[p.piece_type] * (1 if p.color == color else -1) for p in board.piece_map().values())


def value(board, move):
    """(kind, number) for `move`, from the mover's side."""
    me = board.turn
    board.push(move)
    try:
        if board.is_checkmate():
            return 100_000, "mate 1"
        worst = material(board, me)
        for reply in list(board.legal_moves):
            board.push(reply)
            if board.is_checkmate():
                board.pop()
                return -100_000, "mate -1"
            worst = min(worst, material(board, me))
            board.pop()
        return worst, f"cp {worst}"
    finally:
        board.pop()


board = chess.Board()
for line in sys.stdin:
    words = line.split()
    if not words:
        continue
    if words[0] == "uci":
        print("id name FakeFish 1\nuciok")
    elif words[0] == "isready":
        print("readyok")
    elif words[0] == "position":
        cut = words.index("moves") if "moves" in words else len(words)
        board = chess.Board() if words[1] == "startpos" else chess.Board(" ".join(words[2:cut]))
        for m in words[cut + 1:]:
            board.push_uci(m)
    elif words[0] == "go":
        roots = [chess.Move.from_uci(m) for m in words[words.index("searchmoves") + 1:]] if "searchmoves" in words else list(board.legal_moves)
        (_, text), best = max(((value(board, m), m) for m in roots), key=lambda x: x[0][0])
        print(f"info depth 1 score {text} nodes 1 pv {best.uci()}\nbestmove {best.uci()}")
    elif words[0] == "quit":
        break
    sys.stdout.flush()
