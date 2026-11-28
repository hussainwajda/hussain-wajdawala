# AI logs

Complete exports of the AI sessions used to build this, from the first prompt
on, including the dead ends.

Three of the mistakes recorded in these transcripts are described in
`../DECISIONS.md` under "Where the AI was wrong", and two of them survived
into committed code before a test caught them:

- irradiance grouped by UTC calendar day, which produced a confident and
  entirely false half-hour clock error at all eight stations at once
- a changepoint split chosen by largest median difference, which lands on a
  degenerate boundary rather than the real step
- a digit-transposition check that "explained" coordinates that were already
  correct
