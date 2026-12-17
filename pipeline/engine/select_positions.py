"""Choose what the engine evaluates: common positions, and every move played from them.

A position qualifies if it is in position_stats.parquet, i.e. it has at least `min_sample` games
in some (band, time control) cell. Rates are only shown for those, so nothing else needs an
evaluation. All moves played from a qualifying position are included, however rare: leaving some
out would make the share of players who found a good reply unknown.

The index stores hashes, which can't be turned back into boards. Each board is rebuilt by
replaying the moves of one game that reached it, and checked against its hash.

A second pass (`select_replies`) adds the positions reached right after a mistake. These are often
too rare for position_stats, but a punishment rate only needs `min_sample` replies in one band, all
time controls together (D16).
"""

from __future__ import annotations

from dataclasses import dataclass

import chess
import duckdb

from pipeline.metrics.empirical_score import first_visits_sql
from pipeline.parse import encode


@dataclass(frozen=True)
class Target:
    position_hash: int
    fen: str
    moves: tuple[int, ...]  # encoded moves played from here


def select(con: duckdb.DuckDBPyConnection, positions: str, stats: str) -> list[Target]:
    """`positions` and `stats` are table expressions over the index and the stats table."""
    con.execute(f"CREATE OR REPLACE TEMP TABLE wanted AS SELECT DISTINCT position_hash FROM {stats}")
    played = dict(
        con.execute(
            f"""SELECT position_hash, list(DISTINCT move ORDER BY move)
                FROM {positions} JOIN wanted USING (position_hash) GROUP BY ALL"""
        ).fetchall()
    )
    paths = con.execute(
        f"""
        WITH example AS (  -- the earliest visit, ties broken by game, so reruns pick the same game
            SELECT position_hash, ply, source, game_id
            FROM {positions} JOIN wanted USING (position_hash)
            QUALIFY row_number() OVER (PARTITION BY position_hash ORDER BY ply, source, game_id) = 1
        )
        SELECT e.position_hash, list(p.move ORDER BY p.ply) FILTER (p.ply < e.ply)
        FROM example e JOIN {positions} p ON p.source = e.source AND p.game_id = e.game_id AND p.ply <= e.ply
        GROUP BY e.position_hash ORDER BY e.position_hash
        """
    ).fetchall()
    targets = []
    for h, path in paths:
        board = chess.Board()
        for m in path or []:
            board.push(encode.decode_move(m))
        if encode.position_hash(board) != h:
            raise ValueError(f"replayed game does not reach position {h}")
        targets.append(Target(h, board.fen(), tuple(played[h])))
    return targets


def reply_counts(con: duckdb.DuckDBPyConnection, positions: str, hashes: set[int], min_sample: int) -> list[tuple]:
    """(position_hash, band, time_control, move, games) for the positions in `hashes`.

    Games count once per position (first visit). Only (position, band) pairs with at least
    `min_sample` games over all time controls are kept; a reader pooling fewer time controls must
    check the sample again.
    """
    con.execute("CREATE OR REPLACE TEMP TABLE reply_wanted (position_hash BIGINT)")
    con.executemany("INSERT INTO reply_wanted VALUES (?)", [(h,) for h in hashes])
    subset = f"(SELECT p.* FROM {positions} p JOIN reply_wanted USING (position_hash))"
    return con.execute(
        f"""
        SELECT position_hash, CAST(band AS TINYINT), CAST(time_control AS TINYINT), move,
               CAST(count(*) AS INTEGER) AS games
        FROM ({first_visits_sql(subset)})
        GROUP BY position_hash, band, time_control, move
        QUALIFY sum(count(*)) OVER (PARTITION BY position_hash, band) >= {int(min_sample)}
        ORDER BY ALL
        """
    ).fetchall()


def select_replies(con: duckdb.DuckDBPyConnection, positions: str, after: dict[int, str], min_sample: int) -> list[Target]:
    """Targets for the positions in `after` ({hash: FEN}) with enough replies in some band."""
    played: dict[int, set[int]] = {}
    for h, _band, _tc, move, _games in reply_counts(con, positions, set(after), min_sample):
        played.setdefault(h, set()).add(move)
    targets = []
    for h in sorted(played):
        board = chess.Board(after[h])
        if encode.position_hash(board) != h:
            raise ValueError(f"FEN does not match position {h}")
        targets.append(Target(h, board.fen(), tuple(sorted(played[h]))))
    return targets
