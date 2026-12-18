"""Stream the start of a Lichess monthly dump and keep a rating-stratified sample of games.

    uv run python -m analysis.band_study.sample --month 2026-11 --max-gb 1.5

Reads only the first --max-gb of the compressed file over HTTP, then stops; the full dump is
never stored. Keeps at most --per-bin games for each (time control, White's 100-point rating
bin), so low-rated bins are not swamped by the 1500-2000 bulk. --low-per-bin raises the cap for
bins below --low-below, where the product's users are (D17).

Output: data/samples/lichess_<month>_sample.pgn (git-ignored with the rest of data/).
"""

from __future__ import annotations

import argparse
import io
import re
import time
import urllib.request
from collections import Counter
from pathlib import Path

import zstandard

from pipeline.collect.lichess import URL
from pipeline.config import ROOT, load_config
from pipeline.parse import encode
from pipeline.parse.run_parse import iter_game_texts

HEADER = re.compile(r'^\[(\w+) "([^"]*)"\]', re.MULTILINE)
BIN = 100
MIN_RATING, MAX_RATING = 400, 2600  # bins outside this are dropped


class _CountingReader(io.RawIOBase):
    """Wraps the HTTP response and stops after `limit` compressed bytes."""

    def __init__(self, raw, limit: int):
        self.raw, self.limit, self.read_bytes = raw, limit, 0

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        if self.read_bytes >= self.limit:
            return 0
        n = self.raw.readinto(memoryview(b)[: self.limit - self.read_bytes])
        self.read_bytes += n or 0
        return n or 0


def keep_key(text: str, cfg) -> tuple[int, int] | None:
    """(time_control, white_bin) if the game passes the same filters as the pipeline, else None."""
    h = dict(HEADER.findall(text[:2000]))
    if h.get("Termination") in cfg.skip_terminations or h.get("Result") == "*":
        return None
    if "FEN" in h or h.get("Variant", "Standard") != "Standard":
        return None
    tc = encode.time_control_of(h.get("TimeControl", "-"), cfg.tc_categories, cfg.tc_increment_moves)
    if tc is None:
        return None
    try:
        white, black = int(h["WhiteElo"]), int(h["BlackElo"])
    except (KeyError, ValueError):
        return None
    if not (MIN_RATING <= white < MAX_RATING and MIN_RATING <= black < MAX_RATING):
        return None
    if "1." not in text:  # no moves
        return None
    return tc, white // BIN * BIN


def run(month: str, max_gb: float, per_bin: int, low_per_bin: int | None = None, low_below: int = 0) -> Path:
    cfg = load_config()
    out_dir = ROOT / "data" / "samples"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"lichess_{month}_sample.pgn"

    req = urllib.request.Request(URL.format(month=month), headers={"User-Agent": "chess-at-your-elo-research"})
    kept: Counter = Counter()
    seen = 0
    started = time.perf_counter()

    with urllib.request.urlopen(req) as resp, open(out, "w", encoding="utf-8", newline="\n") as f:
        raw = _CountingReader(resp, int(max_gb * 1e9))
        # read_across_frames: the dump is many zstd frames; the stream ends mid-frame when we stop.
        stream = zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
        text_stream = io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
        try:
            for text in iter_game_texts(text_stream):
                seen += 1
                key = keep_key(text, cfg)
                cap = low_per_bin if low_per_bin is not None and key is not None and key[1] < low_below else per_bin
                if key is not None and kept[key] < cap:
                    kept[key] += 1
                    f.write(text.rstrip("\n") + "\n\n")
                if seen % 200_000 == 0:
                    mb = raw.read_bytes / 1e6
                    print(f"\r{mb:,.0f} MB read, {seen:,} games seen, {sum(kept.values()):,} kept", end="", flush=True)
        except zstandard.ZstdError:
            pass  # truncated final frame: expected when we stop early

    # The last game may be cut off mid-movetext; python-chess will flag it and the parser skips it.
    print(f"\n{seen:,} games seen, {sum(kept.values()):,} kept in {time.perf_counter() - started:.0f}s -> {out}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Rating-stratified sample from a Lichess dump.")
    ap.add_argument("--month", default="2026-11")
    ap.add_argument("--max-gb", type=float, default=1.5, help="compressed GB to read before stopping")
    ap.add_argument("--per-bin", type=int, default=3000, help="max games per (time control, 100-pt bin)")
    ap.add_argument("--low-per-bin", type=int, help="cap for bins below --low-below instead of --per-bin")
    ap.add_argument("--low-below", type=int, default=1500, help="White's rating under which --low-per-bin applies")
    args = ap.parse_args()
    run(args.month, args.max_gb, args.per_bin, args.low_per_bin, args.low_below)


if __name__ == "__main__":
    main()
