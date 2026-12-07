from pathlib import Path

import chess.pgn
import pytest

from pipeline.config import load_config

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def tiny_games() -> dict[str, chess.pgn.Game]:
    """Fixture games keyed by the 8-char id at the end of their Site header."""
    games = {}
    with open(FIXTURES / "tiny.pgn", encoding="utf-8") as f:
        while (g := chess.pgn.read_game(f)) is not None:
            games[g.headers["Site"][-8:]] = g
    return games
