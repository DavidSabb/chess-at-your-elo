"""Load config/*.yaml once. Everything else imports constants from here, never from the YAML."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"


@dataclass(frozen=True)
class Band:
    id: int
    label: str
    lo: int
    hi: int | None  # None = no upper bound; interval is [lo, hi)


@dataclass(frozen=True)
class TimeControlCategory:
    id: int
    name: str
    max_seconds: int | None  # inclusive; None = no upper bound


@dataclass(frozen=True)
class Config:
    bands: tuple[Band, ...]
    tc_increment_moves: int
    tc_categories: tuple[TimeControlCategory, ...]
    max_plies: int
    min_sample: int
    skip_terminations: frozenset[str]
    chunk_games: int
    workers: int | None
    corpora: tuple[str, ...]
    engine_nodes: int
    mistake_loss: float
    punish_keep: float
    raw_dir: Path
    staging_dir: Path
    index_dir: Path
    engine_dir: Path


def _read(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache(maxsize=1)
def load_config() -> Config:
    bands_raw = _read("bands.yaml")["bands"]
    tc_raw = _read("time_controls.yaml")
    pipe = _read("pipeline.yaml")

    bands = tuple(Band(**b) for b in sorted(bands_raw, key=lambda b: b["lo"]))
    _check_bands(bands)
    categories = tuple(TimeControlCategory(**c) for c in tc_raw["categories"])

    return Config(
        bands=bands,
        tc_increment_moves=tc_raw["increment_moves"],
        tc_categories=categories,
        max_plies=pipe["max_plies"],
        min_sample=pipe["min_sample"],
        skip_terminations=frozenset(pipe["skip_terminations"]),
        chunk_games=pipe["parse"]["chunk_games"],
        workers=pipe["parse"]["workers"],
        corpora=tuple(pipe["index"]["corpora"]),
        engine_nodes=pipe["engine"]["nodes"],
        mistake_loss=pipe["punishment"]["mistake_loss"],
        punish_keep=pipe["punishment"]["keep"],
        raw_dir=ROOT / pipe["paths"]["raw"],
        staging_dir=ROOT / pipe["paths"]["staging"],
        index_dir=ROOT / pipe["paths"]["index"],
        engine_dir=ROOT / pipe["paths"]["engine"],
    )


def _check_bands(bands: tuple[Band, ...]) -> None:
    """Bands must start at 0, be contiguous, and only the last may be open-ended."""
    if bands[0].lo != 0:
        raise ValueError("first band must start at 0")
    for a, b in zip(bands, bands[1:]):
        if a.hi != b.lo:
            raise ValueError(f"bands {a.label} and {b.label} are not contiguous")
    if any(b.hi is None for b in bands[:-1]):
        raise ValueError("only the last band may have hi: null")
