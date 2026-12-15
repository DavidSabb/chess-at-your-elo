# Punishment rate: first full run (2026-12-14)

Summary of [05_punishment_rate.ipynb](05_punishment_rate.ipynb), which has the tables. Stockfish 19,
1,000,000 nodes per search, 30,561 searches over 2,242 common positions. Definitions in decision D15.

**1. Almost no mistakes can be rated, and almost no real blunders can.** Of 6,694 mistakes played from
common positions, 140 (2%) have a reply position with enough games to be evaluated. For blunders
(loss 0.40 or more) it is 5 of 1,171. The 3.Qh5 example from notebook 04 is a case in point:
after 3...Nf6?? the most games in any one band and time control is 21, short of the 30 needed, so
Qxf7# cannot be scored as a punishment. The feature as specified works for opening inaccuracies,
not for the blunders under-1200 players most need to see.

**2. Most rated "mistakes" are missed or declined pawns.** Examples: 2.e4 after 1.Nf3 e5 (not
taking on e5), 2...e6 after 1.e4 d5 2.d4 (declining the Blackmar–Diemer pawn). These are real
engine losses of about a pawn. But for them "punishing" mostly means *not giving the pawn back*
(e.g. defending e5 with ...Nc6), which is a looser idea than "spotting the refutation".

**3. On the same mistakes, higher bands punish more often.** Across the 34 mistakes seen in
200–500, 500–900 and 900+, rates are 62%, 69% and 75%; 900+ minus 200–500 is +12 points (95%
interval +8 to +17). The 0–200 band can't be separated: only 13 mistakes reach it, and its
difference from 900+ is +4 points (−4 to +13).

**4. That difference does not depend on the thresholds.** With `mistake_loss` from 0.05 to 0.15
and `keep` from 0.25 to 0.75, the 900+ minus 200–500 gap stays between +10 and +14 points. The
levels move (lower `keep` is stricter, so every rate drops), so the thresholds matter for the
number a user sees, not for the ordering. At 0.20 and above only 2 mistakes are left.

**5. It is not true of every mistake.** After 1.e4 e5 2.Nf3 Bc5, taking on e5 gets *rarer* with
rating: 38%, 29%, 24%, 22%. Stronger players may be avoiding a line they know is tricky, or the
engine's preference for 3.Nxe5 at this node limit is not decisive. Either way, one position's
rate should not be read as a skill measure on its own.

**Caveats.** Time controls are pooled within a band here. Transpositions count twice: 1.e4 d5
2.Nf3 and 1.Nf3 d5 2.e4 are two mistakes that lead to the same reply position and share its games.
Only the immediate reply is judged (D15).

**What would fix coverage.** Evaluating the reply position of every mistake, rare or not, is
about 6,400 positions and 16,400 moves (roughly 23,000 searches, under 2 hours). Even then, with
time controls pooled, only 177 (reply position, band) pairs reach 30 games. The main limit is the
size of the sample (270,367 games), not the engine run.
