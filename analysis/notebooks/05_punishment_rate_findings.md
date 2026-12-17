# Punishment rate: first full run (2026-12-14, updated 2026-12-17)

Summary of [05_punishment_rate.ipynb](05_punishment_rate.ipynb), which has the tables. Stockfish 19,
1,000,000 nodes per search, 31,756 searches. Definitions in decisions D15 and D16.

Updated 2026-12-17, after the coverage fix (D16): the position after each mistake is now evaluated
whenever it has `min_sample` replies in one band over all time controls, even if it is too rare for
position_stats. That added 1,195 searches.

**1. Coverage is better but still thin, especially for blunders.** 296 of 6,694 mistakes (4%) can
now be rated, up from 140. For blunders (loss 0.40 or more) it is 15 of 1,171, up from 5. The
3.Qh5 example from notebook 04 can now be rated in one band: after 3...Nf6??, White players at
200–500 play Qxf7# 76% of the time (n = 55). The other bands still have too few games. The main
limit is the size of the sample (270,367 games), not the engine run.

**2. Most rated "mistakes" are missed or declined pawns.** Examples: 2.e4 after 1.Nf3 e5 (not
taking on e5), 2...e6 after 1.e4 d5 2.d4 (declining the Blackmar–Diemer pawn). These are real
engine losses of about a pawn. But for them "punishing" mostly means *not giving the pawn back*
(e.g. defending e5 with ...Nc6), which is a looser idea than "spotting the refutation".

**3. On the same mistakes, higher bands punish more often.** Across the 101 mistakes seen in
200–500, 500–900 and 900+, rates are 59%, 66% and 70%; 900+ minus 200–500 is +11 points (95%
interval +8 to +13). The 0–200 band now separates too: on the 26 mistakes seen in all four bands,
rates rise 53%, 58%, 64%, 69%, and 900+ minus 0–200 is +17 points (+11 to +22).

**4. That difference does not depend on the thresholds.** With `mistake_loss` from 0.05 to 0.15
and `keep` from 0.25 to 0.75, the 900+ minus 200–500 gap stays between +10 and +16 points. The
levels move (lower `keep` is stricter, so every rate drops), so the thresholds matter for the
number a user sees, not for the ordering. At 0.20 and above only 6 mistakes are left.

**5. It is not true of every mistake.** In the first run, after 1.e4 e5 2.Nf3 Bc5, taking on e5
got *rarer* with rating (38%, 29%, 24%, 22%). Stronger players may avoid a line they know is
tricky, or the engine's preference for 3.Nxe5 at this node limit is not decisive. Either way, one
position's rate should not be read as a skill measure on its own.

**Caveats.** Time controls are pooled within a band. Transpositions count twice: 1.e4 d5 2.Nf3 and
1.Nf3 d5 2.e4 are two mistakes that lead to the same reply position and share its games. Only the
immediate reply is judged (D15).
