import duckdb
import pytest

from pipeline import rating_scale
from pipeline.parse.encode import SOURCE_CHESSCOM, SOURCE_LICHESS


@pytest.mark.parametrize("lichess, chesscom", [(800, 400), (979, 600), (1352, 1000), (1659, 1400), (2500, 2500)])
def test_anchor_points_map_exactly(lichess, chesscom):
    assert rating_scale.to_chesscom(lichess, SOURCE_LICHESS) == pytest.approx(chesscom)


def test_interpolates_and_extrapolates():
    mid = rating_scale.to_chesscom((800 + 979) / 2, SOURCE_LICHESS)
    assert mid == pytest.approx(500)
    assert rating_scale.to_chesscom(400, SOURCE_LICHESS) >= 0  # below the first anchor, clamped
    assert rating_scale.to_chesscom(2800, SOURCE_LICHESS) > 2500  # beyond the last anchor


def test_chesscom_is_identity():
    for r in (100, 650, 1200, 2400):
        assert rating_scale.to_chesscom(r, SOURCE_CHESSCOM) == pytest.approx(r)


@pytest.mark.parametrize("r", [500, 694, 900, 1100, 1588, 2000])
def test_inverse_round_trips(r):
    cc = rating_scale.to_chesscom(r, SOURCE_LICHESS)
    assert rating_scale.from_chesscom(cc, SOURCE_LICHESS) == pytest.approx(r)


@pytest.mark.parametrize("r", [400, 650, 800, 1000, 1352, 1600, 2200, 2900])
@pytest.mark.parametrize("source", [SOURCE_LICHESS, SOURCE_CHESSCOM])
def test_sql_matches_python(r, source):
    sql = rating_scale.chesscom_sql("r", "s")
    got = duckdb.connect().execute(f"SELECT {sql} FROM (SELECT {r} AS r, {source} AS s)").fetchone()[0]
    assert got == pytest.approx(rating_scale.to_chesscom(r, source))
