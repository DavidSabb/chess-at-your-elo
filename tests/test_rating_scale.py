import duckdb
import pytest

from pipeline import rating_scale
from pipeline.parse.encode import SOURCE_CHESSCOM, SOURCE_LICHESS


@pytest.mark.parametrize("lichess, chesscom", [(490, 150), (820, 350), (1090, 550), (1310, 750), (2500, 2500)])
def test_anchor_points_map_exactly(lichess, chesscom):
    assert rating_scale.to_chesscom(lichess, SOURCE_LICHESS) == pytest.approx(chesscom)


def test_interpolates_and_extrapolates():
    mid = rating_scale.to_chesscom((970 + 1090) / 2, SOURCE_LICHESS)
    assert mid == pytest.approx(500)
    assert rating_scale.to_chesscom(400, SOURCE_LICHESS) == pytest.approx(150 - 90 * 100 / 170)  # extrapolated
    assert rating_scale.to_chesscom(100, SOURCE_LICHESS) == 0  # clamped
    assert rating_scale.to_chesscom(2800, SOURCE_LICHESS) > 2500  # beyond the last anchor


BULLET, BLITZ, RAPID, CLASSICAL = 0, 1, 2, 3


@pytest.mark.parametrize("tc", [None, BULLET, RAPID, CLASSICAL])
def test_chesscom_is_identity_outside_blitz(tc):
    for r in (100, 650, 1200, 2400):
        assert rating_scale.to_chesscom(r, SOURCE_CHESSCOM, tc) == pytest.approx(r)


def test_chesscom_blitz_maps_up_to_rapid():
    assert rating_scale.to_chesscom(600, SOURCE_CHESSCOM, BLITZ) == pytest.approx(880)
    assert rating_scale.to_chesscom(3000, SOURCE_CHESSCOM, BLITZ) == pytest.approx(3000)
    for r in (100, 400, 800, 1200):
        assert rating_scale.to_chesscom(r, SOURCE_CHESSCOM, BLITZ) > r


def test_lichess_ignores_time_control():
    for tc in (None, BULLET, BLITZ, RAPID):
        assert rating_scale.to_chesscom(1200, SOURCE_LICHESS, tc) == pytest.approx(650)


@pytest.mark.parametrize("r", [500, 694, 900, 1100, 1588, 2000])
def test_inverse_round_trips(r):
    cc = rating_scale.to_chesscom(r, SOURCE_LICHESS)
    assert rating_scale.from_chesscom(cc, SOURCE_LICHESS) == pytest.approx(r)


@pytest.mark.parametrize("r", [100, 400, 650, 800, 1000, 1352, 1600, 2200, 2900])
@pytest.mark.parametrize("source", [SOURCE_LICHESS, SOURCE_CHESSCOM])
@pytest.mark.parametrize("tc", [BULLET, BLITZ, RAPID, CLASSICAL])
def test_sql_matches_python(r, source, tc):
    sql = rating_scale.chesscom_sql("r", "s", "t")
    got = duckdb.connect().execute(f"SELECT {sql} FROM (SELECT {r} AS r, {source} AS s, {tc} AS t)").fetchone()[0]
    assert got == pytest.approx(rating_scale.to_chesscom(r, source, tc))
