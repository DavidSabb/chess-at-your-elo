"""Lookup and empirical score against a small index built by the real parser and build step."""

import dataclasses
import io

import chess
import chess.pgn
import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from pipeline.index import build as index_build
from pipeline.index.lookup import PositionIndex, game_url, parse_moves
from pipeline.metrics.empirical_score import Score, build_stats
from pipeline.parse import encode
from pipeline.parse.game_to_rows import parse_game
from pipeline.parse.run_parse import GAME_SCHEMA, POSITION_SCHEMA

RAPID, BLITZ = 2, 1
LOW, HIGH = 1, 3  # bands 200-500 and 900+

# (moves, result, white rating, black rating, time control)
GAMES = [
    ("1. e4 e5 2. Qh5 Nc6 3. Bc4 Nf6 4. Qxf7#", "1-0", 300, 310, "600"),
    ("1. e4 e5 2. Qh5 Nc6 3. Bc4 g6 4. Qf3 Nf6 5. d3", "0-1", 320, 330, "600"),
    ("1. e4 e5 2. Qh5 Nc6 3. Bc4 g6 4. Qf3", "1/2-1/2", 340, 350, "600"),
    # Black is in a different band from White.
    ("1. e4 e5 2. Qh5 Nc6 3. Bc4 Qe7", "0-1", 350, 1200, "600"),
    # The starting position occurs three times.
    ("1. Nf3 Nf6 2. Ng1 Ng8 3. Nf3 Nf6 4. Ng1 Ng8 5. d4", "1-0", 400, 410, "600"),
    ("1. e4 e5", "1-0", 300, 300, "180"),
]
SCHOLAR = "1. e4 e5 2. Qh5 Nc6 3. Bc4"


@pytest.fixture(scope="module")
def small_index(tmp_path_factory, cfg):
    root = tmp_path_factory.mktemp("index")
    small = dataclasses.replace(cfg, staging_dir=root / "staging", index_dir=root / "index", corpora=("small",))
    rows, records = [], []
    for i, (moves, result, white, black, tc) in enumerate(GAMES, start=1):
        pgn = (f'[Site "Chess.com"]\n[Link "https://www.chess.com/game/live/{i}"]\n[White "w{i}"]\n[Black "b{i}"]\n'
               f'[Result "{result}"]\n[WhiteElo "{white}"]\n[BlackElo "{black}"]\n[TimeControl "{tc}"]\n\n{moves} {result}\n')
        parsed = parse_game(chess.pgn.read_game(io.StringIO(pgn)), small)
        rows += parsed.rows
        records.append(parsed.record)
    for kind, data, schema in (("positions", rows, POSITION_SCHEMA), ("games", records, GAME_SCHEMA)):
        out = small.staging_dir / "small" / kind
        out.mkdir(parents=True)
        pq.write_table(pa.Table.from_pylist(data, schema=schema), out / "part-000000.parquet")
    index_build.build(small)
    return small


@pytest.fixture(scope="module")
def index(small_index):
    return PositionIndex(small_index.index_dir)


def test_score_is_from_the_side_to_move(index):
    found = index.lookup(parse_moves(SCHOLAR), LOW, [RAPID])
    assert found.plies_back == 0
    assert found.score == Score(wins=1, draws=1, losses=1)  # Black: game 2 won, 3 drawn, 1 lost
    assert found.white_score == Score(1, 1, 1)
    by_move = {found.board.san(m.move): m.score for m in found.moves}
    assert by_move == {"g6": Score(1, 1, 0), "Nf6": Score(0, 0, 1)}


def test_band_is_the_movers(index):
    # Game 4 has White at 350 but Black, who is to move, at 1200.
    found = index.lookup(parse_moves(SCHOLAR), HIGH, [RAPID])
    assert [found.board.san(m.move) for m in found.moves] == ["Qe7"]
    assert found.score == Score(1, 0, 0)


def test_games_are_sorted_by_length_after_the_position(index):
    games = index.lookup(parse_moves(SCHOLAR), LOW, [RAPID]).games
    assert [g.white for g in games] == ["w2", "w1", "w3"]  # 1 and 3 tie; game id decides
    assert [g.plies_after for g in games] == [4, 2, 2]
    assert games[0].url == "https://www.chess.com/game/live/2"


def test_falls_back_to_nearest_ancestor_with_games(index):
    # Nobody in the sample answered 3.Bc4 with 3...h6, so the last two moves are dropped.
    found = index.lookup(parse_moves(SCHOLAR + " h6 4. Qxf7#"), LOW, [RAPID])
    assert found.plies_back == 2
    assert found.board.ply() == 5
    assert found.score.games == 3


def test_no_games_in_band_at_all(index):
    assert index.lookup(parse_moves("1. e4"), 0, [RAPID]) is None


def test_time_controls_are_separate(index):
    e4 = parse_moves("1. e4")
    assert index.lookup(e4, LOW, [BLITZ]).score.games == 1
    assert index.lookup(e4, LOW, [RAPID]).score.games == 3
    assert index.lookup(e4, LOW, [RAPID, BLITZ]).score.games == 4


def test_repeated_position_counts_once_per_game(index):
    found = index.lookup([], LOW, [RAPID])
    assert found.score.games == 5
    assert {found.board.san(m.move): m.score.games for m in found.moves} == {"e4": 4, "Nf3": 1}
    assert [g.white for g in found.games].count("w5") == 1


def test_baseline(index):
    assert index.baseline(chess.WHITE, LOW, [RAPID]) == Score(2, 1, 2)
    assert index.baseline(chess.BLACK, LOW, [RAPID]) == Score(1, 1, 2)


def test_stats_table_matches_lookup_and_applies_min_sample(index, small_index, tmp_path):
    out = (tmp_path / "stats.parquet").as_posix()
    build_stats(index.con, "positions", out, min_sample=3)
    h = encode.position_hash(index.lookup(parse_moves(SCHOLAR), LOW, [RAPID]).board)
    con = duckdb.connect()
    rows = con.execute(
        f"SELECT band, move, games, wins, draws, losses FROM read_parquet('{out}') WHERE position_hash = {h}"
    ).fetchall()
    # The 900+ cell has one game, so it is left out. Moves below the minimum stay when the cell passes.
    assert {(b, chess.Move.uci(encode.decode_move(m)), *rest) for b, m, *rest in rows} == {
        (LOW, "g7g6", 2, 1, 1, 0),
        (LOW, "g8f6", 1, 0, 0, 1),
    }


def test_missing_corpus_keeps_the_old_index(small_index):
    with pytest.raises(SystemExit, match="nope"):
        index_build.build(small_index, corpora=("small", "nope"))
    assert (small_index.index_dir / "games.parquet").exists()


def test_score_interval():
    assert Score(0, 0, 0).score is None and Score(0, 0, 0).interval() is None
    assert Score(1, 2, 1).score == 0.5
    lo, hi = Score(50, 0, 50).interval()
    assert lo == pytest.approx(0.4038, abs=1e-4) and hi == pytest.approx(0.5962, abs=1e-4)
    assert Score(5, 0, 0).interval()[1] == 1.0


def test_parse_moves_rejects_illegal_moves():
    assert parse_moves("") == []
    with pytest.raises(ValueError):
        parse_moves("1. e4 e5 2. Ke3")


def test_lichess_url_opens_at_the_position():
    gid = encode.lichess_id_to_int("abcdEFGH")
    assert game_url(encode.SOURCE_LICHESS, gid, 5) == "https://lichess.org/abcdEFGH#5"
