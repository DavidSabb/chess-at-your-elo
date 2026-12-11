"""Rating-stratified sample of chess.com games, by opponent snowball over the public API.

    uv run python -m pipeline.collect.chesscom --month 2026-11

The API has no "players by rating" endpoint, so the sampling frame is (methodology.md):

1. Seeds: random accounts from the member lists of a few countries. The API caps each list at
   the first 10,000 usernames alphabetically, so seeds are biased towards names starting with
   symbols and digits. Seeds are therefore used ONLY to discover opponents; their own games are
   never kept.
2. Snowball: for each player taken from the queue, fetch their games for one month and keep the
   games that land in a (time class, rating bin) cell that still needs games. Opponents are
   queued with priority to the emptiest cell their rating falls in. chess.com pairs players of
   similar rating, so the walk is steered by matchmaking, not by username.

Cells are keyed on White's rating in that game's own time class, 100 points wide, matching the
Lichess band-study sampler. Ratings are NOT converted here: they stay on chess.com's per-time-class
scale and are converted at build time (decisions.md D10).

Requests are serial with a pause between them, as chess.com asks of API clients, and every
response is cached under data/raw/chesscom/cache/, so a rerun costs no requests. Set
CHESSCOM_CONTACT to an email or URL to include it in the User-Agent, which chess.com requests.
"""

from __future__ import annotations

import argparse
import heapq
import itertools
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

from pipeline.config import load_config

API = "https://api.chess.com/pub"
TIME_CLASSES = ("bullet", "blitz", "rapid")
BIN = 100
DEFAULT_COUNTRIES = ("IE", "NZ", "PT", "SE", "CL", "ZA", "PH", "NG")


class Client:
    def __init__(self, cache_dir: Path, pause: float = 0.6, max_requests: int = 3000):
        self.cache_dir = cache_dir
        self.pause = pause
        self.max_requests = max_requests
        self.requests = 0
        self._last = 0.0
        contact = os.environ.get("CHESSCOM_CONTACT")
        self.user_agent = "chess-at-your-elo research script" + (f" (contact: {contact})" if contact else "")

    def get(self, path: str) -> dict | None:
        """GET {API}{path} as JSON, from cache if present. None for 404/410 (no such data)."""
        cache = self.cache_dir / (path.strip("/").replace("/", "__") + ".json")
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8")) or None
        if self.requests >= self.max_requests:
            raise BudgetExhausted
        for attempt in range(5):
            wait = self.pause - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            req = urllib.request.Request(API + path, headers={"User-Agent": self.user_agent})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    data = {}
                    break
                if e.code == 429 or e.code >= 500:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise
        else:
            raise RuntimeError(f"giving up on {path} after repeated 429/5xx")
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data or None


class BudgetExhausted(Exception):
    pass


def cell_of(game: dict, lo: int, hi: int) -> tuple[str, int] | None:
    """(time_class, White's rating bin) if the game is eligible for the sample, else None.

    Eligible: rated, standard rules, live (not daily), a kept time class, White's rating in range.
    Further filtering (abandoned, unfinished...) happens in the parser, as for every source.
    """
    if not game.get("rated") or game.get("rules") != "chess":
        return None
    if game.get("time_class") not in TIME_CLASSES or "/game/live/" not in game.get("url", ""):
        return None
    rating = game.get("white", {}).get("rating")
    if not isinstance(rating, int) or not lo <= rating < hi:
        return None
    return game["time_class"], rating // BIN * BIN


_LINK = re.compile(r'^\[Link "[^"]*"\]$', re.MULTILINE)


def to_pgn(game: dict) -> str:
    """The game's PGN with the Link header set to its numeric game url (the parser's game id).

    chess.com's own Link header now carries a UUID, which can't be stored as a BIGINT.
    """
    pgn = game["pgn"].strip()
    link = f'[Link "{game["url"]}"]'
    if _LINK.search(pgn):
        return _LINK.sub(link, pgn, count=1)
    head, sep, moves = pgn.partition("\n\n")
    return f"{head}\n{link}{sep}{moves}"


def sample(month: str, lo: int, hi: int, per_cell: int, seeds: int, countries: tuple[str, ...],
           max_requests: int, rng_seed: int = 7) -> Path:
    cfg = load_config()
    year, mm = month.split("-")
    out_dir = cfg.raw_dir / "chesscom"
    client = Client(out_dir / "cache", max_requests=max_requests)
    rng = random.Random(rng_seed)
    cells = [(tc, b) for tc in TIME_CLASSES for b in range(lo, hi, BIN)]
    kept: Counter = Counter()
    seen_games: set[str] = set()
    visited: set[str] = set()
    queue: list[tuple[float, int, str]] = []
    tie = itertools.count()

    def fill(cell: tuple[str, int]) -> float:
        return kept[cell] / per_cell

    def enqueue_opponents(game: dict) -> None:
        for side in ("white", "black"):
            p = game.get(side, {})
            name, rating = p.get("username", "").lower(), p.get("rating")
            if not name or name in visited or not isinstance(rating, int) or not lo <= rating < hi:
                continue
            cell = (game["time_class"], rating // BIN * BIN)
            if kept[cell] < per_cell:
                heapq.heappush(queue, (fill(cell), next(tie), name))

    # 1. seeds: discover opponents only
    pool = []
    for c in countries:
        data = client.get(f"/country/{c}/players")
        pool += (data or {}).get("players", [])
    seed_names = rng.sample(pool, min(seeds, len(pool)))
    for name in seed_names:
        visited.add(name.lower())
        for g in (client.get(f"/player/{name}/games/{year}/{mm}") or {}).get("games", []):
            if cell_of(g, lo, hi):
                enqueue_opponents(g)

    # 2. snowball
    out = out_dir / f"chesscom_{month}_sample.pgn"
    started = time.perf_counter()
    stopped = "queue empty"
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        try:
            while queue and any(kept[c] < per_cell for c in cells):
                _, _, name = heapq.heappop(queue)
                if name in visited:
                    continue
                visited.add(name)
                for g in (client.get(f"/player/{name}/games/{year}/{mm}") or {}).get("games", []):
                    cell = cell_of(g, lo, hi)
                    if cell is None:
                        continue
                    if g["url"] not in seen_games and kept[cell] < per_cell:
                        seen_games.add(g["url"])
                        kept[cell] += 1
                        f.write(to_pgn(g) + "\n\n")
                    enqueue_opponents(g)
                done = sum(min(kept[c], per_cell) for c in cells)
                print(f"\r{client.requests:,} requests, {len(visited):,} players, "
                      f"{done:,}/{per_cell * len(cells):,} cell slots filled", end="", flush=True)
            else:
                stopped = "all cells full" if queue else "queue empty"
        except BudgetExhausted:
            stopped = "request budget reached"

    summary = {
        "month": month, "rating_range": [lo, hi], "bin": BIN, "per_cell": per_cell,
        "time_classes": TIME_CLASSES, "countries": countries, "seeds": len(seed_names),
        "rng_seed": rng_seed, "players_visited": len(visited), "requests": client.requests,
        "games_kept": sum(kept.values()), "stopped": stopped,
        "elapsed_s": round(time.perf_counter() - started),
        "cells": {f"{tc}:{b}": kept[(tc, b)] for tc, b in cells},
    }
    (out_dir / f"chesscom_{month}_sample.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n{summary['games_kept']:,} games kept ({stopped}) -> {out}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Rating-stratified chess.com sample by opponent snowball.")
    ap.add_argument("--month", default="2026-11")
    ap.add_argument("--lo", type=int, default=100, help="lowest rating bin (inclusive)")
    ap.add_argument("--hi", type=int, default=1600, help="rating ceiling (exclusive)")
    ap.add_argument("--per-cell", type=int, default=1500, help="max games per (time class, 100-pt bin)")
    ap.add_argument("--seeds", type=int, default=40)
    ap.add_argument("--countries", default=",".join(DEFAULT_COUNTRIES))
    ap.add_argument("--max-requests", type=int, default=3000)
    args = ap.parse_args()
    sample(args.month, args.lo, args.hi, args.per_cell, args.seeds,
           tuple(args.countries.split(",")), args.max_requests)


if __name__ == "__main__":
    main()
