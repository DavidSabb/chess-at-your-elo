import json

import chess
import pytest

from pipeline.parse import encode
from tests.conftest import FIXTURES

POSITIONS = [
    chess.STARTING_FEN,
    "r3k2r/pppq1ppp/2n1b3/3pp3/8/2NPBN2/PPPQ1PPP/R3K2R w KQkq - 0 1",  # both castlings
    "8/1P6/8/8/8/8/6p1/K6k w - - 0 1",  # white promotion, incl. underpromotions
    "8/1P6/8/8/8/8/6p1/K6k b - - 0 1",  # black promotion
    "rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3",  # en passant
]


@pytest.mark.parametrize("fen", POSITIONS)
def test_move_round_trip_every_legal_move(fen):
    board = chess.Board(fen)
    codes = set()
    for move in board.legal_moves:
        code = encode.encode_move(move)
        assert 0 <= code < 1 << 15  # fits signed SMALLINT
        assert encode.decode_move(code) == move
        codes.add(code)
    assert len(codes) == board.legal_moves.count()  # no two moves share a code


def test_promotion_codes_are_distinct():
    pieces = [None, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN]
    codes = {encode.encode_move(chess.Move(chess.B7, chess.B8, promotion=p)) for p in pieces}
    assert len(codes) == 5


@pytest.mark.parametrize("bad", [-1, 1 << 15, 5 << 12])
def test_decode_rejects_bad_codes(bad):
    with pytest.raises(ValueError):
        encode.decode_move(bad)


def test_known_hashes_match_polyglot():
    """Shared with the extension's TypeScript tests: both must reproduce these values."""
    cases = json.loads((FIXTURES / "known_hashes.json").read_text())
    for case in cases:
        board = chess.Board(case["fen"])
        assert encode.position_hash(board) == case["signed"], case["name"]
        assert encode.to_unsigned64(case["signed"]) == int(case["polyglot_hex"], 16)


def test_signed_hash_in_bigint_range():
    board = chess.Board()
    for san in ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6"]:
        board.push_san(san)
        h = encode.position_hash(board)
        assert -(1 << 63) <= h < 1 << 63


@pytest.mark.parametrize(
    "rating, band",
    [(0, 0), (199, 0), (200, 1), (499, 1), (500, 2), (899, 2), (900, 3), (3000, 3)],
)
def test_band_edges_are_half_open(cfg, rating, band):
    assert encode.band_of(rating, cfg.bands) == band


@pytest.mark.parametrize(
    "tc, category",
    [
        ("15+0", 0),     # ultrabullet folded into bullet
        ("60+0", 0),
        ("120+1", 0),    # 160s
        ("180+0", 1),    # 180s: first blitz value
        ("300+3", 1),    # 420s
        ("480+0", 2),    # first rapid value
        ("600+0", 2),
        ("900+15", 3),   # 1500s: first classical value
        ("1800+0", 3),
        ("60", 0),       # chess.com: no increment written
        ("180", 1),
        ("600", 2),
        ("1800", 3),
    ],
)
def test_time_control_categories(cfg, tc, category):
    assert encode.time_control_of(tc, cfg.tc_categories, cfg.tc_increment_moves) == category


@pytest.mark.parametrize("tc", ["-", "", "abc", "1/86400", "0", "+5"])
def test_time_control_rejects_correspondence_and_junk(cfg, tc):
    assert encode.time_control_of(tc, cfg.tc_categories, cfg.tc_increment_moves) is None


def test_results():
    assert encode.result_for_white("1-0") == 1
    assert encode.result_for_white("0-1") == -1
    assert encode.result_for_white("1/2-1/2") == 0
    assert encode.result_for_white("*") is None
    assert encode.result_for_mover(1, 0) == 1
    assert encode.result_for_mover(1, 1) == -1
    assert encode.result_for_mover(0, 1) == 0


@pytest.mark.parametrize("gid", ["00000000", "zzzzzzzz", "ZZZZZZZZ", "abcdEFGH", "0aB9xYz1"])
def test_lichess_id_round_trip(gid):
    n = encode.lichess_id_to_int(gid)
    assert 0 <= n < 1 << 48
    assert encode.int_to_lichess_id(n) == gid


def test_lichess_id_from_site():
    assert encode.lichess_id_from_site("https://lichess.org/abcdEFGH") == "abcdEFGH"
    assert encode.lichess_id_from_site("https://lichess.org/abcdEFGH/") == "abcdEFGH"


def test_chesscom_id_from_url():
    assert encode.chesscom_id_from_url("https://www.chess.com/game/live/186466981288") == 186466981288
    for bad in ("https://www.chess.com/game/daily/123", "https://www.chess.com/game/live/5c6ab08b-d799"):
        with pytest.raises(ValueError):
            encode.chesscom_id_from_url(bad)
