import json

import chess
import pytest

from pipeline.parse import encode
from pipeline.parse.game_to_rows import POSITION_COLUMNS, SkipGame, parse_game
from tests.conftest import FIXTURES


def test_scholars_mate_rows(tiny_games, cfg):
    """1.e4 e5 2.Bc4 Nc6 3.Qh5 Nf6 4.Qxf7# — worked out by hand before writing the parser.

    7 moves -> 7 rows (plies 0..6). The final mate position has no move, so no row (D5).
    White (550) moves on even plies and won; Black (520) on odd plies and lost.
    """
    parsed = parse_game(tiny_games["schol001"], cfg)
    rows = parsed.rows

    assert len(rows) == 7
    assert [r["ply"] for r in rows] == list(range(7))
    for r in rows:
        assert set(r) == set(POSITION_COLUMNS)
        white_to_move = r["ply"] % 2 == 0
        assert r["mover_color"] == (0 if white_to_move else 1)
        assert r["mover_rating"] == (550 if white_to_move else 520)
        assert r["result"] == (1 if white_to_move else -1)
        assert r["time_control"] == 1  # 300+0 blitz
        assert r["game_id"] == encode.lichess_id_to_int("schol001")
        assert r["source"] == encode.SOURCE_LICHESS

    # Row 0 is the starting position, with 1.e4 played from it.
    assert rows[0]["position_hash"] == encode.position_hash(chess.Board())
    assert encode.decode_move(rows[0]["move"]) == chess.Move.from_uci("e2e4")

    # Ply 5 is the 3.Qh5 position (Black to move), and Black answered 3...Nf6.
    qh5 = next(c for c in json.loads((FIXTURES / "known_hashes.json").read_text()) if "Qh5" in c["name"])
    assert rows[5]["position_hash"] == qh5["signed"]
    assert encode.decode_move(rows[5]["move"]) == chess.Move.from_uci("g8f6")

    rec = parsed.record
    assert rec["total_plies"] == 7
    assert rec["result"] == 1
    assert (rec["white"], rec["black"]) == ("low_white", "low_black")
    assert (rec["white_rating"], rec["black_rating"]) == (550, 520)


def test_castling_stored_as_king_move(tiny_games, cfg):
    rows = parse_game(tiny_games["castle02"], cfg).rows
    moves = [encode.decode_move(r["move"]) for r in rows]
    assert chess.Move.from_uci("e1g1") in moves  # 4.O-O
    assert chess.Move.from_uci("e8c8") in moves  # 8...O-O-O
    assert all(r["result"] == 0 for r in rows)
    assert rows[0]["time_control"] == 2  # 600+5 = 800s rapid


def test_en_passant(tiny_games, cfg):
    rows = parse_game(tiny_games["enpas003"], cfg).rows
    assert encode.decode_move(rows[4]["move"]) == chess.Move.from_uci("e5d6")  # 3.exd6 e.p.
    # Black won and moved on odd plies.
    assert [r["result"] for r in rows] == [-1, 1, -1, 1, -1, 1]


def test_promotion_and_band_edge_ratings(tiny_games, cfg):
    rows = parse_game(tiny_games["promo004"], cfg).rows
    assert encode.decode_move(rows[8]["move"]) == chess.Move.from_uci("b7a8q")
    # 599 and 1200 straddle band edges; raw ratings are stored, bands come later.
    assert {r["mover_rating"] for r in rows if r["mover_color"] == 0} == {599}
    assert {r["mover_rating"] for r in rows if r["mover_color"] == 1} == {1200}


def test_ply_cap(tiny_games, cfg):
    parsed = parse_game(tiny_games["breyer05"], cfg)
    assert len(parsed.rows) == cfg.max_plies == 20
    assert parsed.rows[-1]["ply"] == 19
    assert parsed.record["total_plies"] == 30  # uncapped


@pytest.mark.parametrize(
    "gid, reason",
    [
        ("skip9600", "variant"),
        ("skipelo0", "missing_rating"),
        ("skipunfn", "unfinished"),
        ("skipabnd", "termination"),
        ("skipcorr", "correspondence"),
        ("skipillg", "parse_error"),
    ],
)
def test_skipped_games(tiny_games, cfg, gid, reason):
    with pytest.raises(SkipGame, match=reason):
        parse_game(tiny_games[gid], cfg)


@pytest.fixture(scope="module")
def chesscom_games():
    games = []
    with open(FIXTURES / "chesscom.pgn", encoding="utf-8") as f:
        while (g := chess.pgn.read_game(f)) is not None:
            games.append(g)
    return games


def test_chesscom_game_parses(chesscom_games, cfg):
    parsed = parse_game(chesscom_games[0], cfg)
    assert parsed.record["source"] == encode.SOURCE_CHESSCOM
    assert parsed.record["game_id"] == 186466981288
    assert parsed.record["time_control"] == 2  # "600": 10 minutes, no increment -> rapid
    assert parsed.record["result"] == -1
    assert {r["source"] for r in parsed.rows} == {encode.SOURCE_CHESSCOM}
    assert parsed.rows[0]["mover_rating"] == 312 and parsed.rows[1]["mover_rating"] == 298


def test_chesscom_abandoned_and_daily_are_skipped(chesscom_games, cfg):
    with pytest.raises(SkipGame, match="termination"):
        parse_game(chesscom_games[1], cfg)
    with pytest.raises(SkipGame, match="correspondence"):
        parse_game(chesscom_games[2], cfg)


def test_unknown_source_is_skipped(tiny_games, cfg):
    game = tiny_games["schol001"]
    original = game.headers["Site"]
    game.headers["Site"] = "https://example.org/abc"
    try:
        with pytest.raises(SkipGame, match="unknown_source"):
            parse_game(game, cfg)
    finally:
        game.headers["Site"] = original
