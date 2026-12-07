# chess-at-your-elo

A position-context tool for chess analysis, aimed at players under 1200.

Engine evaluations assume perfect play, and master databases show games between players who know the theory. Neither describes what happens at lower ratings. This project answers a different question: **from this position, what do players at my rating actually play, and how does it turn out?**

## What it does

- **Played Here:** for any position, lists real games from your rating band that reached it, with the move played and the result, so you can see how it actually went.
- **Human Eval:** scores a position by how players in your band actually perform from it, alongside the engine's evaluation. Where the two disagree, it shows why. For example, a move the engine calls a mistake may win most of the time at 600 because few opponents find the refutation.

Both are built on a position index made from public game archives. Every position is stored with the move played, the rating of the player who played it, and the result. Games are grouped by the rating of the player to move, not the average of both players' ratings, which avoids a known distortion in existing opening explorers.
