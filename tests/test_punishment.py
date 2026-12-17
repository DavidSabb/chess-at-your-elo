"""Selection, engine evaluation (with a stand-in engine) and the punishment rate."""

import sys

import chess
import duckdb
import pytest

from pipeline.engine.evaluate import run
from pipeline.engine.select_positions import Target, reply_counts, select, select_replies
from pipeline.index.lookup import parse_moves
from pipeline.metrics.punishment_rate import compute, mistake_replies, move_losses, win_chance
from pipeline.parse import encode
from tests.conftest import FIXTURES

FAKE = [sys.executable, str(FIXTURES / "fake_engine.py")]


def after(text):
    board = chess.Board()
    for m in parse_moves(text):
        board.push(m)
    return board


def enc(uci):
    return encode.encode_move(chess.Move.from_uci(uci))


def target(text, *moves):
    b = after(text)
    return Target(encode.position_hash(b), b.fen(), tuple(enc(m) for m in moves))


def test_win_chance():
    assert win_chance(0, None) == 0.5
    assert win_chance(100, None) == pytest.approx(0.591, abs=1e-3)
    assert win_chance(5000, None) == win_chance(None, 3) == win_chance(1000, None)
    assert win_chance(None, -1) == pytest.approx(1 - win_chance(None, 1))


def test_loss_is_against_the_best_value_found():
    a, b = enc("e2e4"), enc("d2d4")
    # The free search picked e4 at +20, but d4 searched alone came out at +50.
    losses, best = move_losses([(1, None, a, 20, None), (1, a, a, 10, None), (1, b, b, 50, None)])
    assert best == {1: b}
    assert losses[1][b] == 0
    assert losses[1][a] == pytest.approx(win_chance(50, None) - win_chance(20, None))


def test_select_rebuilds_boards():
    con = duckdb.connect()
    con.execute("CREATE TABLE p (position_hash BIGINT, move SMALLINT, source TINYINT, game_id BIGINT, ply SMALLINT)")
    for gid, text in enumerate(["1. e4 e5 2. Nf3", "1. e4 c5", "1. e4 e5 2. f4"], start=1):
        board = chess.Board()
        for ply, m in enumerate(parse_moves(text)):
            con.execute("INSERT INTO p VALUES (?,?,0,?,?)", [encode.position_hash(board), encode.encode_move(m), gid, ply])
            board.push(m)
    open_game, start = after("1. e4 e5"), chess.Board()
    con.execute("CREATE TABLE s AS SELECT unnest([?, ?]) AS position_hash",
                [encode.position_hash(open_game), encode.position_hash(start)])
    got = {t.fen: set(t.moves) for t in select(con, "p", "s")}
    assert got == {open_game.fen(): {enc("g1f3"), enc("f2f4")}, start.fen(): {enc("e2e4")}}


def test_evaluate_then_punish_then_resume(tmp_path):
    # 3...Nf6 allows Qxf7#. 3...g6 does not, but it lets the queen be taken or go away.
    before = target("1. e4 e5 2. Bc4 Nc6 3. Qh5", "g8f6", "g7g6")
    reply = target("1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6", "h5f7", "h5f3")
    out = tmp_path / "evals"
    assert run([before, reply], FAKE, out, nodes=1000, workers=2) == 6
    assert run([before, reply], FAKE, out, nodes=1000, workers=2) == 0  # all cached
    assert run([before], FAKE, out, nodes=2000, workers=1) == 3  # another node limit is another run

    rows = duckdb.connect().execute(
        f"SELECT position_hash, move, best_move, cp, mate FROM read_parquet('{out.as_posix()}/*.parquet') WHERE node_limit = 1000"
    ).fetchall()
    by_key = {(h, m): (cp, mate) for h, m, _, cp, mate in rows}
    assert by_key[(before.position_hash, enc("g8f6"))] == (None, -1)
    assert by_key[(reply.position_hash, enc("h5f7"))] == (None, 1)

    stats = [(reply.position_hash, 1, 2, enc("h5f7"), 30), (reply.position_hash, 1, 2, enc("h5f3"), 10)]
    result = compute([before, reply], rows, stats, mistake_loss=0.1, keep=0.5)
    nf6 = [r for r in result if r["move"] == enc("g8f6")]
    assert [(r["band"], r["time_control"], r["games"], r["punished"]) for r in nf6] == [(1, 2, 40, 30)]
    assert nf6[0]["best_reply"] == enc("h5f7")


def test_no_rate_while_replies_are_unevaluated():
    before, reply = target("1. e4 e5 2. Bc4 Nc6 3. Qh5", "g8f6"), target("1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6", "h5f7", "h5f3")
    evals = [(before.position_hash, None, enc("g7g6"), 50, None), (before.position_hash, enc("g8f6"), enc("g8f6"), None, -1),
             (reply.position_hash, None, enc("h5f7"), None, 1)]
    stats = [(reply.position_hash, 1, 2, enc("h5f7"), 30), (reply.position_hash, 1, 2, enc("h5f3"), 10)]
    assert compute([before, reply], evals, stats, 0.1, 0.5) == []


def test_replies_pool_time_controls_and_count_games_once(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE p (position_hash BIGINT, move SMALLINT, source TINYINT, game_id BIGINT, ply SMALLINT,"
                " band TINYINT, time_control TINYINT)")
    reply = after("1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6")
    h, mate, retreat = encode.position_hash(reply), enc("h5f7"), enc("h5f3")
    games = ([(mate, 1, 0)] * 2 + [(mate, 1, 1)] * 1 + [(retreat, 1, 2)] * 1  # band 1: 4 games over 3 time controls
             + [(mate, 2, 0)] * 2)  # band 2: 2 games
    for gid, (move, band, tc) in enumerate(games):
        con.execute("INSERT INTO p VALUES (?,?,0,?,7,?,?)", [h, move, gid, band, tc])
    con.execute("INSERT INTO p VALUES (?,?,0,0,9,1,0)", [h, retreat])  # same game again: not counted
    rows = reply_counts(con, "p", {h}, min_sample=3)
    assert rows == [(h, 1, 0, mate, 2), (h, 1, 1, mate, 1), (h, 1, 2, retreat, 1)]
    got = select_replies(con, "p", {h: reply.fen()}, min_sample=3)
    assert [(t.position_hash, set(t.moves)) for t in got] == [(h, {mate, retreat})]
    assert select_replies(con, "p", {h: reply.fen()}, min_sample=5) == []


def test_mistake_replies():
    before = target("1. e4 e5 2. Bc4 Nc6 3. Qh5", "g8f6", "g7g6")
    losses = {before.position_hash: {enc("g8f6"): 0.45, enc("g7g6"): 0.0}}
    reply = after("1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6")
    assert mistake_replies([before], losses, 0.1) == {encode.position_hash(reply): reply.fen()}
