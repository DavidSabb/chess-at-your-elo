"""Convert source ratings to the chess.com rapid scale (docs/decisions.md D10).

Bands are defined on the chess.com scale; each source's ratings are stored as-is and converted
here. The same mapping is available as a Python function and as a SQL expression so analysis
and the index build cannot disagree.
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from pipeline.config import CONFIG_DIR
from pipeline.parse.encode import SOURCE_CHESSCOM, SOURCE_LICHESS

_SOURCE_NAMES = {SOURCE_LICHESS: "lichess", SOURCE_CHESSCOM: "chesscom"}


@lru_cache(maxsize=1)
def anchors() -> dict[int, tuple[tuple[float, float], ...]]:
    with open(CONFIG_DIR / "rating_scale.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)["sources"]
    out = {}
    for source_id, name in _SOURCE_NAMES.items():
        pts = tuple(sorted((float(a), float(b)) for a, b in raw[name]["anchors"]))
        if len(pts) < 2 or any(p[0] >= q[0] for p, q in zip(pts, pts[1:])):
            raise ValueError(f"{name}: need >= 2 anchors with strictly increasing source ratings")
        out[source_id] = pts
    return out


def _interp(pts: tuple[tuple[float, float], ...], x: float) -> float:
    """Piecewise-linear through pts, extending the end segments' slopes beyond the ends."""
    i = next((i for i in range(1, len(pts) - 1) if x < pts[i][0]), len(pts) - 1)
    (x0, y0), (x1, y1) = pts[i - 1], pts[i]
    return y0 + (x - x0) * (y1 - y0) / (x1 - x0)


def to_chesscom(rating: float, source: int) -> float:
    return max(0.0, _interp(anchors()[source], rating))


def from_chesscom(rating: float, source: int) -> float:
    """Inverse mapping: the source rating that corresponds to a chess.com rapid rating."""
    return _interp(tuple((y, x) for x, y in anchors()[source]), rating)


def chesscom_sql(rating_col: str = "mover_rating", source_col: str = "source") -> str:
    """SQL expression converting `rating_col` (on `source_col`'s scale) to chess.com rapid."""
    cases = []
    rating_col = f"CAST({rating_col} AS DOUBLE)"  # literals parse as DECIMAL and would overflow
    for source_id, pts in anchors().items():
        segs = []
        inner = list(zip(pts, pts[1:]))
        for k, ((x0, y0), (x1, y1)) in enumerate(inner):
            expr = f"{y0} + ({rating_col} - {x0}) * {(y1 - y0) / (x1 - x0)!r}"
            if k == len(inner) - 1:
                segs.append(f"ELSE {expr}")
            else:
                segs.append(f"WHEN {rating_col} < {x1} THEN {expr}")
        body = segs[0].removeprefix("ELSE ") if len(segs) == 1 else f"CASE {' '.join(segs)} END"
        cases.append(f"WHEN {source_col} = {source_id} THEN {body}")
    return f"greatest(0, CASE {' '.join(cases)} END)"
