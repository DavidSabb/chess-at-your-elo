"""Download a monthly Lichess standard-rated dump into data/raw/.

    uv run python -m pipeline.collect.lichess 2013-01

Recent months are tens of GB compressed. Early months (2013) are a few MB: use those for
pipeline development.
"""

from __future__ import annotations

import argparse
import re
import urllib.request
from pathlib import Path

from pipeline.config import load_config

URL = "https://database.lichess.org/standard/lichess_db_standard_rated_{month}.pgn.zst"


def download(month: str, force: bool = False) -> Path:
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError("month must look like 2013-01")
    cfg = load_config()
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    url = URL.format(month=month)
    dest = cfg.raw_dir / url.rsplit("/", 1)[-1]
    if dest.exists() and not force:
        print(f"already have {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
        return dest

    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "chess-at-your-elo-research"})
    with urllib.request.urlopen(req) as resp, open(tmp, "wb") as out:
        total = int(resp.headers.get("Content-Length", 0))
        done = 0
        while block := resp.read(1 << 20):
            out.write(block)
            done += len(block)
            if total:
                print(f"\r{done / 1e6:,.1f} / {total / 1e6:,.1f} MB", end="", flush=True)
    tmp.replace(dest)
    print(f"\nsaved {dest}")
    return dest


def main() -> None:
    ap = argparse.ArgumentParser(description="Download a Lichess monthly dump.")
    ap.add_argument("month", help="YYYY-MM")
    ap.add_argument("--force", action="store_true", help="re-download even if present")
    args = ap.parse_args()
    download(args.month, args.force)


if __name__ == "__main__":
    main()
