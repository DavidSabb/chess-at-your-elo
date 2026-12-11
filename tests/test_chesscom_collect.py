import io

import chess.pgn

from pipeline.collect.chesscom import cell_of, to_pgn
from pipeline.config import load_config
from pipeline.parse import encode
from pipeline.parse.game_to_rows import parse_game

PGN = """[Event "Live Chess"]
[Site "Chess.com"]
[White "a"]
[Black "b"]
[Result "1-0"]
[WhiteElo "412"]
[BlackElo "398"]
[TimeControl "600"]
[Termination "a won by resignation"]
[Link "https://www.chess.com/game/live/5c6ab08b-d799-11f1-bf9c-42cc0801000f"]

1. e4 e5 2. Qh5 Nc6 1-0"""


def game(**over):
    g = {
        "url": "https://www.chess.com/game/live/186466981288",
        "pgn": PGN,
        "rated": True,
        "rules": "chess",
        "time_class": "rapid",
        "white": {"rating": 412, "username": "a"},
        "black": {"rating": 398, "username": "b"},
    }
    g.update(over)
    return g


def test_cell_of_keeps_rated_live_standard_games():
    assert cell_of(game(), 100, 1600) == ("rapid", 400)


def test_cell_of_rejects_ineligible_games():
    assert cell_of(game(rated=False), 100, 1600) is None
    assert cell_of(game(rules="chess960"), 100, 1600) is None
    assert cell_of(game(time_class="daily"), 100, 1600) is None
    assert cell_of(game(url="https://www.chess.com/game/daily/123"), 100, 1600) is None
    assert cell_of(game(white={"rating": 1700, "username": "a"}), 100, 1600) is None


def test_to_pgn_replaces_uuid_link_and_parses():
    pgn = to_pgn(game())
    assert '[Link "https://www.chess.com/game/live/186466981288"]' in pgn
    assert "5c6ab08b" not in pgn
    parsed = parse_game(chess.pgn.read_game(io.StringIO(pgn)), load_config())
    assert parsed.record["game_id"] == 186466981288
    assert parsed.record["source"] == encode.SOURCE_CHESSCOM


def test_to_pgn_adds_link_when_missing():
    no_link = PGN.replace('[Link "https://www.chess.com/game/live/5c6ab08b-d799-11f1-bf9c-42cc0801000f"]\n', "")
    pgn = to_pgn(game(pgn=no_link))
    assert '[Link "https://www.chess.com/game/live/186466981288"]' in pgn
    assert chess.pgn.read_game(io.StringIO(pgn)).headers["White"] == "a"
