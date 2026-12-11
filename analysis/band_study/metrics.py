"""Aggregate the band-study features per 100-point rating bin and find natural band breaks.

Used by analysis/notebooks/02_band_cutpoints.ipynb. Everything here is on the source's
own rating scale (Lichess); conversion to chess.com happens in the notebook.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import duckdb

from pipeline.config import ROOT

BIN = 100

# A move counts toward per-move skill rates only if the mover had at least this many seconds
# left (when the clock is known). Time-scramble moves measure the clock, not the player.
MIN_CLOCK = 15


def connect(study: str = "band_study") -> duckdb.DuckDBPyConnection:
    """Views over one study's output folder (data/samples/<study>/)."""
    base = (ROOT / "data" / "samples" / study).as_posix()
    con = duckdb.connect()
    for name in ("moves", "openings", "games"):
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{base}/{name}/*.parquet')")
    return con


def wilson(k: np.ndarray, n: np.ndarray, z: float = 1.96) -> tuple[np.ndarray, np.ndarray]:
    """95% Wilson score interval for a binomial proportion."""
    n = np.where(n > 0, n, np.nan)  # empty bins give NaN, not a divide-by-zero warning
    p = k / n
    denom = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / denom
    half = z * np.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
    return centre - half, centre + half


def bin_metrics(con, time_controls: tuple[int, ...] = (1, 2)) -> pd.DataFrame:
    """Per-move skill rates per 100-point bin of the MOVER's rating.

    blunder_rate     share of moves leaving >= 2 points of material en prise (net of captures)
    punish_rate      when the mover could win >= 2 points by capture, share of times they did
    mate1_rate       when a mate in one existed, share of times the mover played it
    """
    tcs = ",".join(map(str, time_controls))
    df = con.execute(
        f"""
        SELECT mover_rating // {BIN} * {BIN}                        AS bin,
               count(*)                                             AS moves,
               count(*) FILTER (net_loss >= 2)                      AS blunders,
               count(*) FILTER (opp >= 2)                           AS chances,
               count(*) FILTER (opp >= 2 AND took >= 2)             AS punished,
               count(*) FILTER (mate1_avail)                        AS mates,
               count(*) FILTER (mate1_found)                        AS mates_found
        FROM moves
        WHERE time_control IN ({tcs})
          AND (clock IS NULL OR clock >= {MIN_CLOCK})
          AND ply >= 2
        GROUP BY ALL ORDER BY bin
        """
    ).df()
    for name, k, n in (
        ("blunder_rate", "blunders", "moves"),
        ("punish_rate", "punished", "chances"),
        ("mate1_rate", "mates_found", "mates"),
    ):
        df[name] = df[k] / df[n]
        df[f"{name}_lo"], df[f"{name}_hi"] = wilson(df[k].to_numpy(float), df[n].to_numpy(float))
    games = con.execute(
        f"""
        SELECT white_rating // {BIN} * {BIN} AS bin, count(*) AS games,
               avg(ended_in_mate::INT) AS mate_finish_rate, avg(plies) AS mean_plies
        FROM games WHERE time_control IN ({tcs}) GROUP BY ALL
        """
    ).df()
    return df.merge(games, on="bin", how="left")


def opening_divergence(con, time_controls: tuple[int, ...] = (1, 2), min_each: int = 30) -> pd.DataFrame:
    """Jensen-Shannon divergence of move choice between every pair of bins.

    For each position reached at least `min_each` times in both bins, compare the distribution
    of moves played; average over positions, weighted by the smaller of the two counts.
    Low divergence = the two bins choose the same moves from the same positions.
    """
    tcs = ",".join(map(str, time_controls))
    counts = con.execute(
        f"""
        SELECT mover_rating // {BIN} * {BIN} AS bin, position_hash, move, count(*) AS n
        FROM openings WHERE time_control IN ({tcs}) AND ply >= 2
        GROUP BY ALL
        """
    ).df()
    totals = counts.groupby(["bin", "position_hash"])["n"].sum().rename("total").reset_index()
    counts = counts.merge(totals, on=["bin", "position_hash"])
    counts["p"] = counts["n"] / counts["total"]

    bins = sorted(counts["bin"].unique())
    by_bin = {b: counts[counts["bin"] == b] for b in bins}
    rows = []
    for i, a in enumerate(bins):
        for b in bins[i:]:
            rows.append({"a": a, "b": b, "jsd": _pair_jsd(by_bin[a], by_bin[b], min_each)})
    out = pd.DataFrame(rows)
    sym = pd.concat([out, out.rename(columns={"a": "b", "b": "a"})]).drop_duplicates(["a", "b"])
    return sym.pivot(index="a", columns="b", values="jsd").sort_index().sort_index(axis=1)


def _pair_jsd(x: pd.DataFrame, y: pd.DataFrame, min_each: int) -> float:
    tx = x[["position_hash", "total"]].drop_duplicates()
    ty = y[["position_hash", "total"]].drop_duplicates()
    common = tx.merge(ty, on="position_hash", suffixes=("_x", "_y"))
    common = common[(common["total_x"] >= min_each) & (common["total_y"] >= min_each)]
    if common.empty:
        return np.nan
    keep = set(common["position_hash"])
    px = x[x["position_hash"].isin(keep)][["position_hash", "move", "p"]]
    py = y[y["position_hash"].isin(keep)][["position_hash", "move", "p"]]
    j = px.merge(py, on=["position_hash", "move"], how="outer", suffixes=("_x", "_y")).fillna(0.0)
    m = (j["p_x"] + j["p_y"]) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        kl_x = np.where(j["p_x"] > 0, j["p_x"] * np.log2(j["p_x"] / m), 0.0)
        kl_y = np.where(j["p_y"] > 0, j["p_y"] * np.log2(j["p_y"] / m), 0.0)
    j["half"] = (kl_x + kl_y) / 2
    per_pos = j.groupby("position_hash")["half"].sum()
    w = common.set_index("position_hash")[["total_x", "total_y"]].min(axis=1)
    return float(np.average(per_pos.loc[w.index], weights=w))


def split_half_jsd(con, bins: list[int], time_controls: tuple[int, ...] = (1, 2), min_each: int = 15) -> pd.DataFrame:
    """Noise baseline for opening_divergence.

    Splits each bin's opening rows into two random halves, then compares half vs half of the
    SAME bin (pure sampling noise) and half vs half of the NEXT bin. A neighbour difference
    is real only if it clearly exceeds the same-bin figure.
    """
    tcs = ",".join(map(str, time_controls))
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE halves AS
        SELECT mover_rating // {BIN} * {BIN} AS bin, position_hash, move,
               CAST(random() < 0.5 AS INT) AS h
        FROM openings WHERE time_control IN ({tcs}) AND ply >= 2
        """
    )

    def dist(b: int, h: int) -> pd.DataFrame:
        d = con.execute(
            f"SELECT position_hash, move, count(*) AS n FROM halves WHERE bin = {b} AND h = {h} GROUP BY ALL"
        ).df()
        t = d.groupby("position_hash")["n"].sum().rename("total").reset_index()
        d = d.merge(t, on="position_hash")
        d["p"] = d["n"] / d["total"]
        return d

    rows = []
    for b in bins:
        a0, a1, n1 = dist(b, 0), dist(b, 1), dist(b + BIN, 1)
        rows.append({"bin": b, "same_bin": _pair_jsd(a0, a1, min_each), "next_bin": _pair_jsd(a0, n1, min_each)})
    return pd.DataFrame(rows)


def standardise(df: pd.DataFrame, features: list[str]) -> np.ndarray:
    x = df[features].to_numpy(float)
    return (x - x.mean(0)) / x.std(0)


def gvf_for_breaks(x: np.ndarray, bins: np.ndarray, breaks: list[int]) -> float:
    """Goodness of variance fit of a given banding: share of between-bin variation it explains."""
    idx = [0] + [int(np.flatnonzero(bins >= b)[0]) for b in breaks] + [len(bins)]
    total = ((x - x.mean(0)) ** 2).sum()
    within = sum(((x[i:j] - x[i:j].mean(0)) ** 2).sum() for i, j in zip(idx, idx[1:]))
    return float(1 - within / total)


def segment(values: np.ndarray, weights: np.ndarray, k: int) -> tuple[list[int], float]:
    """Optimal split of an ordered sequence into k contiguous groups (Fisher/Jenks natural breaks).

    values: (n_bins, n_features), already standardised. weights: (n_bins,), e.g. move counts.
    Minimises the weighted within-group sum of squares by dynamic programming.
    Returns (indices where each new group starts, excluding 0; goodness of variance fit).
    """
    n = len(values)
    w = weights / weights.sum()

    def sse(i: int, j: int) -> float:  # cost of grouping bins i..j-1
        ww = w[i:j]
        mu = np.average(values[i:j], axis=0, weights=ww)
        return float((ww[:, None] * (values[i:j] - mu) ** 2).sum())

    cost = np.full((k + 1, n + 1), np.inf)
    back = np.zeros((k + 1, n + 1), dtype=int)
    cost[0, 0] = 0.0
    for g in range(1, k + 1):
        for j in range(g, n + 1):
            for i in range(g - 1, j):
                c = cost[g - 1, i] + sse(i, j)
                if c < cost[g, j]:
                    cost[g, j], back[g, j] = c, i
    starts, j = [], n
    for g in range(k, 0, -1):
        i = back[g, j]
        starts.append(i)
        j = i
    starts = sorted(starts)[1:]
    total = sse(0, n)
    return starts, 1 - cost[k, n] / total if total > 0 else 1.0
