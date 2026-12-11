"""Pure encoding functions.

Every encoding here is a decision recorded in docs/decisions.md. Change both together:
data written with one encoding cannot be read with another.
"""

from __future__ import annotations

import chess
import chess.polyglot

from pipeline.config import Band, TimeControlCategory

# --- D1: moves ------------------------------------------------------------------------

_PROMO_CODE = {None: 0, chess.KNIGHT: 1, chess.BISHOP: 2, chess.ROOK: 3, chess.QUEEN: 4}
_PROMO_PIECE = {code: piece for piece, code in _PROMO_CODE.items()}


def encode_move(move: chess.Move) -> int:
    """from | to << 6 | promo << 12. Fits a signed SMALLINT."""
    return move.from_square | (move.to_square << 6) | (_PROMO_CODE[move.promotion] << 12)


def decode_move(code: int) -> chess.Move:
    if not 0 <= code < 1 << 15:
        raise ValueError(f"move code out of range: {code}")
    promo = code >> 12
    if promo not in _PROMO_PIECE:
        raise ValueError(f"bad promotion bits in move code: {code}")
    return chess.Move(code & 0x3F, (code >> 6) & 0x3F, promotion=_PROMO_PIECE[promo])


# --- D2: position key -----------------------------------------------------------------

_U64 = 1 << 64
_I64_MAX = (1 << 63) - 1


def to_signed64(h: int) -> int:
    return h - _U64 if h > _I64_MAX else h


def to_unsigned64(h: int) -> int:
    return h + _U64 if h < 0 else h


def position_hash(board: chess.Board) -> int:
    """Polyglot Zobrist hash, reinterpreted as a signed 64-bit int for BIGINT columns."""
    return to_signed64(chess.polyglot.zobrist_hash(board))


# --- D3: results ----------------------------------------------------------------------

_WHITE_RESULT = {"1-0": 1, "0-1": -1, "1/2-1/2": 0}


def result_for_white(result: str) -> int | None:
    """1 / 0 / -1 from White's side; None for '*' or anything unrecognised."""
    return _WHITE_RESULT.get(result)


def result_for_mover(white_result: int, mover_color: int) -> int:
    """mover_color: 0 white, 1 black."""
    return white_result if mover_color == 0 else -white_result


# --- D4: bands ------------------------------------------------------------------------


def band_of(rating: int, bands: tuple[Band, ...]) -> int:
    for b in bands:
        if rating >= b.lo and (b.hi is None or rating < b.hi):
            return b.id
    raise ValueError(f"rating {rating} is in no band")


# --- D6: time control -----------------------------------------------------------------


def time_control_of(
    tc: str, categories: tuple[TimeControlCategory, ...], increment_moves: int
) -> int | None:
    """'300+0' (Lichess) or '600' (chess.com, no increment) -> category id.

    None for correspondence ('-' on Lichess, '1/86400' for chess.com daily) or unparseable values.
    """
    base_str, sep, inc_str = tc.partition("+")
    try:
        base, inc = int(base_str), int(inc_str) if sep else 0
    except ValueError:
        return None
    if base <= 0:
        return None
    seconds = base + increment_moves * inc
    for c in categories:
        if c.max_seconds is None or seconds <= c.max_seconds:
            return c.id
    return None


# --- D7: game ids ---------------------------------------------------------------------

SOURCE_LICHESS = 0
SOURCE_CHESSCOM = 1

_B62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_B62_INDEX = {ch: i for i, ch in enumerate(_B62)}
LICHESS_ID_LEN = 8


def lichess_id_to_int(game_id: str) -> int:
    if len(game_id) != LICHESS_ID_LEN:
        raise ValueError(f"lichess id must be {LICHESS_ID_LEN} chars: {game_id!r}")
    n = 0
    for ch in game_id:
        n = n * 62 + _B62_INDEX[ch]  # KeyError on a non-base62 char is intended
    return n


def int_to_lichess_id(n: int) -> str:
    chars = []
    for _ in range(LICHESS_ID_LEN):
        n, r = divmod(n, 62)
        chars.append(_B62[r])
    if n:
        raise ValueError("value too large for a lichess id")
    return "".join(reversed(chars))


def lichess_id_from_site(site: str) -> str:
    """'https://lichess.org/abcdEFGH' -> 'abcdEFGH'."""
    return site.rstrip("/").rsplit("/", 1)[-1][:LICHESS_ID_LEN]


def chesscom_id_from_url(url: str) -> int:
    """'https://www.chess.com/game/live/186466981288' -> 186466981288. Only live games have
    numeric ids in this form; daily (correspondence) games are skipped before this point."""
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    if "/game/live/" not in url or not tail.isdigit():
        raise ValueError(f"not a chess.com live game url: {url!r}")
    return int(tail)
