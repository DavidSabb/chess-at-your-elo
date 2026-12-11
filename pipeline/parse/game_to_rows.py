"""One parsed PGN game -> one games-table record + up to max_plies position rows.

A row is the position BEFORE a move, plus that move (docs/decisions.md D5).
Bands are not assigned here; build.py does that (D4).
"""

from __future__ import annotations

from dataclasses import dataclass

import chess
import chess.pgn

from pipeline.config import Config
from pipeline.parse import encode

POSITION_COLUMNS = (
    "position_hash",
    "move",
    "mover_rating",
    "mover_color",
    "time_control",
    "result",
    "game_id",
    "source",
    "ply",
)


class SkipGame(Exception):
    """Raised for games excluded by D8. The message is the skip reason, used for counting."""


@dataclass(frozen=True)
class ParsedGame:
    record: dict
    rows: list[dict]


def _rating(headers: chess.pgn.Headers, key: str) -> int:
    value = headers.get(key, "?")
    try:
        rating = int(value)
    except ValueError:
        raise SkipGame("missing_rating") from None
    if not 0 <= rating < 1 << 15:
        raise SkipGame("rating_out_of_range")
    return rating


def _game_id(h: chess.pgn.Headers) -> tuple[int, int]:
    """(game_id, source) from the headers. Lichess: base-62 id in Site. chess.com: numeric id in
    Link (the sampler writes the numeric game url there; see pipeline/collect/chesscom.py)."""
    site = h.get("Site", "")
    try:
        if "lichess.org" in site:
            return encode.lichess_id_to_int(encode.lichess_id_from_site(site)), encode.SOURCE_LICHESS
        if site.lower() == "chess.com":
            return encode.chesscom_id_from_url(h.get("Link", "")), encode.SOURCE_CHESSCOM
    except (ValueError, KeyError):
        raise SkipGame("bad_game_id") from None
    raise SkipGame("unknown_source")


def parse_game(game: chess.pgn.Game, cfg: Config) -> ParsedGame:
    h = game.headers

    if game.errors:
        raise SkipGame("parse_error")
    if h.get("Variant", "Standard").lower() not in ("standard", "chess"):
        raise SkipGame("variant")
    if "FEN" in h or h.get("SetUp") == "1":
        raise SkipGame("custom_start")
    termination = h.get("Termination", "").lower()
    if any(t.lower() in termination for t in cfg.skip_terminations):
        raise SkipGame("termination")

    white_result = encode.result_for_white(h.get("Result", "*"))
    if white_result is None:
        raise SkipGame("unfinished")

    tc = encode.time_control_of(h.get("TimeControl", "-"), cfg.tc_categories, cfg.tc_increment_moves)
    if tc is None:
        raise SkipGame("correspondence")

    ratings = (_rating(h, "WhiteElo"), _rating(h, "BlackElo"))

    game_id, source = _game_id(h)

    moves = list(game.mainline_moves())
    if not moves:
        raise SkipGame("no_moves")

    board = game.board()
    rows = []
    for ply, move in enumerate(moves[: cfg.max_plies]):
        mover_color = 0 if board.turn == chess.WHITE else 1
        rows.append(
            {
                "position_hash": encode.position_hash(board),
                "move": encode.encode_move(move),
                "mover_rating": ratings[mover_color],
                "mover_color": mover_color,
                "time_control": tc,
                "result": encode.result_for_mover(white_result, mover_color),
                "game_id": game_id,
                "source": source,
                "ply": ply,
            }
        )
        board.push(move)

    record = {
        "game_id": game_id,
        "source": source,
        "white": h.get("White", "?"),
        "black": h.get("Black", "?"),
        "white_rating": ratings[0],
        "black_rating": ratings[1],
        "time_control": tc,
        "tc_raw": h.get("TimeControl", ""),
        "result": white_result,
        "total_plies": len(moves),
        "utc_date": h.get("UTCDate", h.get("Date", "")),
    }
    return ParsedGame(record=record, rows=rows)
