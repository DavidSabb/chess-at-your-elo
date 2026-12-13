"""Empirical score: how players in a band actually score from a position (docs/decisions.md D14).

    uv run python -m pipeline.metrics.empirical_score

Writes data/index/position_stats.parquet, one row per (position, band, time control, move), for
position cells with at least `min_sample` games. This is the table the serving layer loads.

`first_visits_sql` and `Score` are shared with pipeline/index/lookup.py so a live lookup and the
precomputed table cannot disagree.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import duckdb

from pipeline.config import Config, load_config


def first_visits_sql(positions: str) -> str:
    """Rows of `positions`, keeping one per game and position: the first time it was reached.

    A position can repeat inside a game. Counting it twice would count one result twice.
    """
    return f"""
        SELECT * FROM {positions}
        QUALIFY row_number() OVER (PARTITION BY position_hash, source, game_id ORDER BY ply) = 1
    """


@dataclass(frozen=True)
class Score:
    """Results from one side's perspective. A draw counts as half a point."""

    wins: int
    draws: int
    losses: int

    @property
    def games(self) -> int:
        return self.wins + self.draws + self.losses

    @property
    def score(self) -> float | None:
        return (self.wins + 0.5 * self.draws) / self.games if self.games else None

    def interval(self, z: float = 1.96) -> tuple[float, float] | None:
        """95% Wilson interval for the score. Treats it as a win rate, which overstates the
        variance when there are draws, so the interval is slightly wide rather than too narrow."""
        n = self.games
        if not n:
            return None
        p = self.score
        denom = 1 + z**2 / n
        centre = (p + z**2 / (2 * n)) / denom
        half = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
        return max(0.0, centre - half), min(1.0, centre + half)

    def flipped(self) -> Score:
        """The same games from the other side."""
        return Score(self.losses, self.draws, self.wins)


def build_stats(con: duckdb.DuckDBPyConnection, positions: str, out: str, min_sample: int) -> int:
    """Aggregate `positions` (a table, view or read_parquet call) to `out`. Returns rows written."""
    con.execute(
        f"""
        COPY (
            SELECT position_hash, CAST(band AS TINYINT) AS band,
                   CAST(time_control AS TINYINT) AS time_control, move,
                   CAST(count(*) AS INTEGER)                      AS games,
                   CAST(count(*) FILTER (result = 1) AS INTEGER)  AS wins,
                   CAST(count(*) FILTER (result = 0) AS INTEGER)  AS draws,
                   CAST(count(*) FILTER (result = -1) AS INTEGER) AS losses
            FROM ({first_visits_sql(positions)})
            GROUP BY position_hash, band, time_control, move
            QUALIFY sum(count(*)) OVER (PARTITION BY position_hash, band, time_control) >= {int(min_sample)}
            ORDER BY position_hash, band, time_control, games DESC, move
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    return con.execute(f"SELECT count(*) FROM read_parquet('{out}')").fetchone()[0]


def main(cfg: Config | None = None) -> None:
    cfg = cfg or load_config()
    positions = f"read_parquet('{cfg.index_dir.as_posix()}/positions/**/*.parquet', hive_partitioning = true)"
    out = (cfg.index_dir / "position_stats.parquet").as_posix()
    con = duckdb.connect()
    started = time.perf_counter()
    rows = build_stats(con, positions, out, cfg.min_sample)
    print(f"{rows:,} rows in {time.perf_counter() - started:.1f}s -> {out}")
    print(f"\npositions with at least {cfg.min_sample} games:")
    names = {c.id: c.name for c in cfg.tc_categories}
    labels = {b.id: b.label for b in cfg.bands}
    for tc, band, n in con.execute(
        f"SELECT time_control, band, count(DISTINCT position_hash) FROM read_parquet('{out}') GROUP BY ALL ORDER BY ALL"
    ).fetchall():
        print(f"  {names[tc]:<10}{labels[band]:<9}{n:>7,}")


if __name__ == "__main__":
    main()
