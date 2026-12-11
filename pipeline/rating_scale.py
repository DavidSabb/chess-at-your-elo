"""Convert source ratings to the chess.com rapid scale (docs/decisions.md D10, D12).

Bands are defined on the chess.com rapid scale; each source's ratings are stored as-is and
converted here. A source can give separate anchors per time control (chess.com keeps a separate
rating per time class, and its blitz numbers run lower than its rapid ones for the same play). The same mapping is available as a Python function and as a SQL expression so analysis
and the index build cannot disagree.
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from pipeline.config import CONFIG_DIR, load_config
from pipeline.parse.encode import SOURCE_CHESSCOM, SOURCE_LICHESS

_SOURCE_NAMES = {SOURCE_LICHESS: "lichess", SOURCE_CHESSCOM: "chesscom"}


Anchors = tuple[tuple[float, float], ...]


def _check(name: str, raw) -> Anchors:
    pts = tuple(sorted((float(a), float(b)) for a, b in raw))
    if len(pts) < 2 or any(p[0] >= q[0] for p, q in zip(pts, pts[1:])):
        raise ValueError(f"{name}: need >= 2 anchors with strictly increasing source ratings")
    return pts


@lru_cache(maxsize=1)
def _table() -> dict[tuple[int, int | None], Anchors]:
    """{(source, time_control id or None for the source's default): anchors}."""
    with open(CONFIG_DIR / "rating_scale.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)["sources"]
    tc_ids = {c.name: c.id for c in load_config().tc_categories}
    out: dict[tuple[int, int | None], Anchors] = {}
    for source_id, name in _SOURCE_NAMES.items():
        out[(source_id, None)] = _check(name, raw[name]["anchors"])
        for tc_name, pts in (raw[name].get("by_time_control") or {}).items():
            if tc_name not in tc_ids:
                raise ValueError(f"{name}: unknown time control {tc_name!r}")
            out[(source_id, tc_ids[tc_name])] = _check(f"{name}/{tc_name}", pts)
    return out


def anchors(source: int, time_control: int | None = None) -> Anchors:
    """Anchors for (source, time control), falling back to the source's default."""
    t = _table()
    return t.get((source, time_control), t[(source, None)])


def _interp(pts: tuple[tuple[float, float], ...], x: float) -> float:
    """Piecewise-linear through pts, extending the end segments' slopes beyond the ends."""
    i = next((i for i in range(1, len(pts) - 1) if x < pts[i][0]), len(pts) - 1)
    (x0, y0), (x1, y1) = pts[i - 1], pts[i]
    return y0 + (x - x0) * (y1 - y0) / (x1 - x0)


def to_chesscom(rating: float, source: int, time_control: int | None = None) -> float:
    return max(0.0, _interp(anchors(source, time_control), rating))


def from_chesscom(rating: float, source: int, time_control: int | None = None) -> float:
    """Inverse mapping: the source rating that corresponds to a chess.com rapid rating."""
    return _interp(tuple((y, x) for x, y in anchors(source, time_control)), rating)


def _piecewise_sql(pts: Anchors, rating_col: str) -> str:
    segs = []
    inner = list(zip(pts, pts[1:]))
    for k, ((x0, y0), (x1, y1)) in enumerate(inner):
        expr = f"{y0} + ({rating_col} - {x0}) * {(y1 - y0) / (x1 - x0)!r}"
        segs.append(f"ELSE {expr}" if k == len(inner) - 1 else f"WHEN {rating_col} < {x1} THEN {expr}")
    return segs[0].removeprefix("ELSE ") if len(segs) == 1 else f"CASE {' '.join(segs)} END"


def chesscom_sql(rating_col: str = "mover_rating", source_col: str = "source",
                 tc_col: str = "time_control") -> str:
    """SQL expression converting `rating_col` (on the scale of `source_col` and `tc_col`) to
    chess.com rapid. Per-time-control anchors are tested before the source's default."""
    rating_col = f"CAST({rating_col} AS DOUBLE)"  # literals parse as DECIMAL and would overflow
    table = _table()
    cases = [
        f"WHEN {source_col} = {s} AND {tc_col} = {tc} THEN {_piecewise_sql(pts, rating_col)}"
        for (s, tc), pts in table.items() if tc is not None
    ] + [
        f"WHEN {source_col} = {s} THEN {_piecewise_sql(pts, rating_col)}"
        for (s, tc), pts in table.items() if tc is None
    ]
    return f"greatest(0, CASE {' '.join(cases)} END)"
