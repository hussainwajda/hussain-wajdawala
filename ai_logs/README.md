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

## What is in here

`claude-code-session-01.jsonl` is the raw session record from Claude Code,
copied straight out of its own store and not tidied: every prompt I typed,
every reply, every tool call and its output, the compaction summary, and the
turns where I was told the approach was wrong. One line of JSON per event.

Two notes on it, so nothing looks hidden:

- One string is replaced. My other account's email address appears in the
  harness metadata on many lines and is now `[redacted-second-email]`. The
  address on line 2 of the README is untouched. Nothing else was changed.
- The data pack is not in here. Eight fragments of station rows and a handful
  of NMEA sentences appear where I was reading evidence; the pack itself was
  never pasted into a prompt, and it is not committed anywhere in this repo.
