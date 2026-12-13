"""Look up one position in the index: the empirical score, the moves played and the real games.

    uv run python -m pipeline.index.lookup "1. e4 e5 2. Bc4 Nc6 3. Qh5" --rating 450 --tc rapid

This is Played Here plus the empirical score bar, as a library and a command line. If no game in
the band reached the position, it walks back to the most recent ancestor that has games and says
how far back it went (docs/decisions.md D14).
"""

from __future__ import annotations

import argparse
import io
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import chess
import chess.pgn
import duckdb

from pipeline.config import load_config
from pipeline.metrics.empirical_score import Score, first_visits_sql
from pipeline.parse import encode


@dataclass(frozen=True)
class MoveStats:
    move: chess.Move
    score: Score  # from the mover's side


@dataclass(frozen=True)
class GameRow:
    white: str
    black: str
    white_rating: int  # on the source's own scale
    black_rating: int
    tc_raw: str
    move: chess.Move  # played from this position
    result: int  # White's perspective
    plies_after: int
    url: str


@dataclass(frozen=True)
class Lookup:
    board: chess.Board  # the position the numbers describe
    plies_back: int  # 0 = the position asked for; n = an ancestor n plies earlier
    score: Score  # from the side to move in `board`
    moves: list[MoveStats]
    games: list[GameRow]

    @property
    def white_score(self) -> Score:
        return self.score if self.board.turn == chess.WHITE else self.score.flipped()


def parse_moves(text: str) -> list[chess.Move]:
    """Moves from a PGN fragment such as '1. e4 e5 2. Bc4'. Raises ValueError on an illegal move."""
    log = logging.getLogger("chess.pgn")
    level = log.level
    log.setLevel(logging.CRITICAL)  # the error is raised below, not logged
    try:
        game = chess.pgn.read_game(io.StringIO(text))
    finally:
        log.setLevel(level)
    if game is None:
        return []
    if game.errors:
        raise ValueError(f"could not read moves: {game.errors[0]}")
    return list(game.mainline_moves())


def game_url(source: int, game_id: int, ply: int) -> str:
    """Link to the game. Lichess links open at `ply`; chess.com links open the game."""
    if source == encode.SOURCE_LICHESS:
        return f"https://lichess.org/{encode.int_to_lichess_id(game_id)}#{ply}"
    return f"https://www.chess.com/game/live/{game_id}"


class PositionIndex:
    def __init__(self, index_dir: Path | None = None):
        base = (index_dir or load_config().index_dir).as_posix()
        self.con = duckdb.connect()
        self.con.execute(
            f"""CREATE VIEW positions AS
                SELECT * FROM read_parquet('{base}/positions/**/*.parquet', hive_partitioning = true)"""
        )
        self.con.execute(f"CREATE VIEW games AS SELECT * FROM read_parquet('{base}/games.parquet')")

    def lookup(self, moves: Sequence[chess.Move], band: int, time_controls: Iterable[int],
               max_games: int = 10) -> Lookup | None:
        """The position after `moves`, or its nearest ancestor with games. None if even the
        starting position has no games in this band and these time controls."""
        tcs = sorted(set(time_controls))
        if not tcs:
            raise ValueError("at least one time control is required")
        board = chess.Board()
        for m in moves:
            if not board.is_legal(m):
                raise ValueError(f"illegal move {m} in {board.fen()}")
            board.push(m)
        for back in range(len(moves) + 1):
            stats = self._moves(board, band, tcs)
            if stats:
                total = Score(
                    sum(s.score.wins for s in stats),
                    sum(s.score.draws for s in stats),
                    sum(s.score.losses for s in stats),
                )
                return Lookup(board, back, total, stats, self._games(board, band, tcs, max_games))
            if board.move_stack:
                board.pop()
        return None

    def baseline(self, color: chess.Color, band: int, time_controls: Iterable[int]) -> Score:
        """How `color` scores over all games in the band, whatever the opening. A position's score
        means little without it: the sample does not pair every band with equal opponents."""
        row = self.con.execute(
            """
            SELECT count(*) FILTER (result = 1), count(*) FILTER (result = 0), count(*) FILTER (result = -1)
            FROM positions WHERE band = ? AND list_contains(?, time_control) AND ply = ?
            """,
            [band, sorted(set(time_controls)), 0 if color == chess.WHITE else 1],
        ).fetchone()
        return Score(*row)

    def _cell(self) -> str:
        return first_visits_sql(
            "(SELECT * FROM positions WHERE position_hash = ? AND band = ? AND list_contains(?, time_control))"
        )

    def _moves(self, board: chess.Board, band: int, tcs: list[int]) -> list[MoveStats]:
        rows = self.con.execute(
            f"""
            SELECT move, count(*) FILTER (result = 1), count(*) FILTER (result = 0), count(*) FILTER (result = -1)
            FROM ({self._cell()}) GROUP BY move ORDER BY count(*) DESC, move
            """,
            [encode.position_hash(board), band, tcs],
        ).fetchall()
        return [MoveStats(encode.decode_move(m), Score(w, d, l)) for m, w, d, l in rows]

    def _games(self, board: chess.Board, band: int, tcs: list[int], limit: int) -> list[GameRow]:
        rows = self.con.execute(
            f"""
            SELECT g.white, g.black, g.white_rating, g.black_rating, g.tc_raw, p.move, g.result,
                   g.total_plies - p.ply AS plies_after, source, game_id, p.ply
            FROM ({self._cell()}) p JOIN games g USING (source, game_id)
            ORDER BY plies_after DESC, source, game_id LIMIT ?
            """,
            [encode.position_hash(board), band, tcs, limit],
        ).fetchall()
        return [
            GameRow(w, b, wr, br, tc, encode.decode_move(m), res, after, game_url(src, gid, ply))
            for w, b, wr, br, tc, m, res, after, src, gid, ply in rows
        ]


def _rate(s: Score, min_sample: int) -> str:
    """A percentage, or only the count when the sample is below the minimum."""
    if s.games < min_sample:
        return f"{s.games} games, too few for a rate"
    lo, hi = s.interval()
    return f"{s.score:.0%} ({lo:.0%}-{hi:.0%}), {s.games:,} games"


def main() -> None:
    cfg = load_config()
    tc_ids = {c.name: c.id for c in cfg.tc_categories}
    ap = argparse.ArgumentParser(description="How players in a rating band do from a position.")
    ap.add_argument("moves", help='moves from the start, e.g. "1. e4 e5 2. Bc4 Nc6 3. Qh5"')
    ap.add_argument("--rating", type=int, required=True, help="chess.com rapid rating; picks the band")
    ap.add_argument("--tc", default="blitz,rapid", help=f"comma-separated: {', '.join(tc_ids)}")
    ap.add_argument("--games", type=int, default=5, help="games to list")
    args = ap.parse_args()
    if args.rating < 0:
        ap.error("--rating must be 0 or more")
    try:
        tcs = [tc_ids[t.strip()] for t in args.tc.split(",")]
        moves = parse_moves(args.moves)
    except KeyError as e:
        ap.error(f"unknown time control {e}")
    except ValueError as e:
        ap.error(str(e))

    band = encode.band_of(args.rating, cfg.bands)
    label = next(b.label for b in cfg.bands if b.id == band)
    index = PositionIndex()
    found = index.lookup(moves, band, tcs, args.games)
    if found is None:
        print(f"No games at {label} in these time controls.")
        return

    side = "White" if found.board.turn == chess.WHITE else "Black"
    if found.plies_back:
        print(f"No games at {label} from this position; showing {found.score.games:,} "
              f"from {found.plies_back} plies earlier.")
    print(f"{found.board.fen()}\n{side} to move, {side} rated {label}, {args.tc}\n")
    print(f"{side} scores {_rate(found.score, cfg.min_sample)}")
    print(f"{side} overall in this band: {_rate(index.baseline(found.board.turn, band, tcs), cfg.min_sample)}\n")
    for s in found.moves[:8]:
        share = s.score.games / found.score.games
        played = f"{share:>4.0%}" if found.score.games >= cfg.min_sample else "    "
        print(f"  {found.board.san(s.move):<7}{played}  {_rate(s.score, cfg.min_sample)}")
    print("\nGames, longest continuation first:")
    for g in found.games:
        result = {1: "1-0", 0: "1/2", -1: "0-1"}[g.result]
        print(f"  {g.white} ({g.white_rating}) - {g.black} ({g.black_rating})  {g.tc_raw}  "
              f"{found.board.san(g.move)}  {result}  {g.plies_after} plies after  {g.url}")


if __name__ == "__main__":
    main()
