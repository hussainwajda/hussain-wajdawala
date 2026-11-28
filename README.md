Hussain Wajdawala
TODO-your-email@example.com
TODO-unlisted-video-link
Run: `python3 check.py /path/to/ridgeline_data_pack`

---

# Ridgeline network data checker

Reads a Ridgeline weather-station data pack, decides which records are
trustworthy, and writes `flags.csv` — one row per problem judged to be real.

```
python3 check.py /path/to/ridgeline_data_pack
```

Writes `flags.csv` into the directory you run it from.
Python 3.9+, **standard library only** — nothing to install.

## Output

`flags.csv` columns, as specified in the brief:

| column | meaning |
|---|---|
| `station_id` | e.g. `S03` |
| `channel` | a column name from the data, or `all`, or `metadata` |
| `start_utc`, `end_utc` | `YYYY-MM-DD HH:MM` |
| `issue` | a few words |
| `action` | `exclude`, `correct` or `keep` (keep = looks odd but is real) |
| `note` | one sentence of evidence; if `correct`, how |

## What each check does

Filled in as the checks land. See `DECISIONS.md` for the judgement calls and
what I did not get to.

## Repository layout

```
check.py          one-command entry point
qc/               the checks, one module per layer
tests/            golden expectations + a synthetic unseen pack
report.html       one-page report for the network coordinator
DECISIONS.md      the judgement calls, in my own words
flags.csv         output for the pack I was given
ai_logs/          complete AI chat exports
```
