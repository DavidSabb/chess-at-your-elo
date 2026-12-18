# chess-at-your-elo

Chess engines assume perfect play, and opening databases are mostly built from strong players' games. Neither says much about a game between two 600s. This project looks at what players at a given rating actually play from a position, and how it turns out for them. It is aimed at players under 1200.

I built a Python pipeline that turns public chess.com and Lichess games into a searchable index of opening positions, split into four rating bands: 0-200, 200-500, 500-900 and 900+ (chess.com rapid ratings).

## Example

Black's replies to the early queen attack, for players rated 200-500:

```
> uv run python -m pipeline.index.lookup "1. e4 e5 2. Bc4 Nc6 3. Qh5" --rating 450 --tc rapid

Black scores 51% (44%-59%), 165 games
Black overall in this band: 51% (50%-51%), 18,135 games

  g6      53%  60% (50%-70%), 87 games
  Nh6     17%  28 games, too few for a rate
  Nf6     10%  17 games, too few for a rate
```

The first percentage is how often the move is played and the second is how well it scores, with a 95% interval. The full output also links to real games that reached the position.

## What I found

The current index has 818,532 games from October and November 2026.

- **Ratings don't match across sites.** Going by how often players blunder and take free pieces, a Lichess 1200 plays about like a chess.com 650. A published conversion I tried first put them around 835, so I measured my own.
- **Stronger players punish mistakes more often, but not by a huge amount.** On the same 101 opening mistakes, the 200-500 band found a good reply 59% of the time and the 900+ band 70%.
- **Scholar's mate works less often as ratings go up.** In the position above, Black stops the mate 52% of the time at 0-200 (only 44 games), 83% at 200-500 and 92% at 500-900.

![Blunder rate, punish rate and mate-in-1 rate by rating](analysis/figures/chesscom_skill_curves.png)

## How it works

1. Download games from the chess.com API and the Lichess monthly dumps.
2. Parse the first 10 moves of each game into one row per position, with the move played, the rating of the player to move and the result.
3. Convert ratings to one scale and build a Parquet index that DuckDB can query.
4. Run Stockfish on the common positions to find mistakes and check how often the next move punishes them.

## Running it

You need Python 3.12+ and [uv](https://docs.astral.sh/uv/). The scripts are PowerShell. This builds a small index from an old Lichess month, enough to try the lookup:

```
uv sync
.\scripts\fetch_sample.ps1
.\scripts\rebuild_index.ps1 data\raw\lichess_db_standard_rated_2013-01.pgn.zst
uv run python -m pipeline.index.lookup "1. e4 e5 2. Nf3" --rating 1000
```

Your numbers will differ from the ones above, which use the full sample. The game data is too big for the repo; [docs/methodology.md](docs/methodology.md) explains how it was collected. Run the tests with `uv run pytest`.

## Limitations

- The samples are balanced by rating, so they are not a random draw of all games.
- Most mistakes are too rare to rate. Only 296 of 6,694 had enough games, and most of those are small opening errors rather than big blunders.
- The rating conversion could not be measured above about 850 on chess.com.

## Still to do

- Human Eval: one score showing how players in a band really do from a position, next to the engine's evaluation
- Export the index to MySQL
- More games, so more blunders can be rated

The notebooks are in [analysis/notebooks](analysis/notebooks), and the reasons behind each design choice are in [docs/decisions.md](docs/decisions.md).
