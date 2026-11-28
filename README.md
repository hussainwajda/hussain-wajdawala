Hussain Wajdawala
TODO-your-email@example.com
TODO-unlisted-video-link
Run: `python3 check.py /path/to/ridgeline_data_pack`

---

# Ridgeline network data checker

Reads a Ridgeline weather-station data pack, works out which readings can be
trusted, and writes `flags.csv` — one row per problem judged to be real.

```
python3 check.py /path/to/ridgeline_data_pack
```

`flags.csv` is written into the directory you run it from. Python 3.9 or
later, **standard library only** — nothing to install, no virtual environment,
no network access.

| File | What it is |
|---|---|
| `flags.csv` | output for the pack I was given: 12 problems |
| `report.html` | one page for the network coordinator, prints on A4 |
| `DECISIONS.md` | the judgement calls, in my own words |
| `make_report.py` | regenerates `report.html` from a pack |
| `ai_logs/` | complete AI chat exports |

## What each check does

Six layers run in order, cheapest and most certain first. Each is independent
and does not consult the others, which is what makes them worth believing —
and why a seventh step is needed to merge what they repeat.

**1. Structure** (`qc/structure.py`) — needs one CSV.
Duplicate timestamps, records that step backwards, gaps against the declared
logging interval, rows that cannot be read. It reports symptoms and refuses to
name causes: a block of repeating timestamps is a *repeated block* when the
overlapping records agree in every column and a *backwards clock step* when
they disagree, which is the whole difference between "de-duplicating is
lossless" and "two different moments share one label".

**2. Physical limits** (`qc/bounds.py`) — needs one CSV.
Readings that cannot be measurements of the atmosphere. Humidity above
saturation, temperature outside anything recorded on Earth, pressure outside a
window derived from the station's own elevation. Isolated spikes are found
without a list of sentinel values — the test is behavioural, the reading must
jump out and back again, because −999 is obviously an error code but −40 is a
real temperature. Also checks that a tipping bucket is reporting whole tips.

**3. Persistence** (`qc/persistence.py`) — needs one CSV.
A dead sensor keeps returning its last good reading, so the series stays
plausible while meaning nothing. The signature is impossible stillness. Each
quantity declares the value it may legitimately rest at and for how long,
because a rain gauge reading zero through a dry month and a pyranometer
reading zero every night are the two longest runs of identical readings in any
weather record and both are correct.

**4. GPS** (`qc/gps.py`) — needs `gps/*.nmea`.
The receiver is the only witness outside the logger. Clock offset against
`$GPRMC`, characterised rather than just measured: a whole number of hours is a
logger left on local time, a steadily growing offset is a clock running free.
Position and elevation against `stations.csv`, including an explicit test for
whether one adjacent digit swap turns the install sheet into the receiver's
value. Corrupt-sentence rate against the rest of the network.

**5. Sunlight** (`qc/solar.py`) — needs `stations.csv`.
Where a station is fixes when the sun is highest over it to within a minute,
so irradiance is a clock the logger cannot influence — and unlike the GPS file,
it still exists when the receiver has died. Days are cut at **local solar
midnight**, not UTC midnight; getting that wrong produces a confident,
uniform, entirely false half-hour error at every station west of about 60°.

**6. The neighbours** (`qc/network.py`) — needs four or more stations.
The faults the first five layers cannot see: a barometer 8 hPa high reports
perfectly ordinary pressures. Temperature is compared after undoing the height
difference, pressure after reduction to sea level, wind and sunlight as ratios
because a wrong calibration constant is a factor. Rain is compared by
accumulation over a week, since any single interval is almost always zero
everywhere. Only a *change* in a station's standing against its neighbours is
reported, never the standing itself — otherwise every station with an unusual
site is flagged for being where it is.

**7. Adjudication** (`qc/adjudicate.py`).
Merges findings that are one problem seen from different directions — S06's
clock is seen by four separate checks and gets one row with four reasons. Reads
the maintenance log, which may only ever **confirm**: a volunteer note can
explain a fault the data already shows, never create one. Decides the final
action, and downgrades a correction the evidence will not carry.

Every threshold is in `qc/config.py` with the reason it has that value.

## Tests

```
python3 -m unittest discover -s tests
```

113 tests, no dependencies. They never read the supplied pack, which cannot be
committed; they build synthetic packs with known faults injected.

The one worth looking at is `tests/test_unseen_pack.py`, which is the brief's
"it must work on a pack it has not seen" made executable — six differently
named stations in the southern hemisphere, east of Greenwich, logging every
five minutes, in a different year, with a different set of faults. It asserts
both that every injected fault is found and that no healthy station is flagged.
It found a real bug the supplied pack could never have revealed.

To check the output against the supplied pack as well:

```
RIDGELINE_PACK=/path/to/pack python3 -m unittest discover -s tests
```

## What I did not get to

- **A fault present from the very first reading is invisible to layer 6.** With
  no good stretch to compare against, a barometer 8 hPa out for the whole
  record cannot be told from a station that simply reads differently. Only a
  reference instrument settles it. There is a test recording this.
- **Wind direction gets structural and persistence checks only.** It is a
  circular quantity and the comparisons used for everything else are wrong for
  it; doing it properly needs vector means.
- **Rain before a gauge fully blocks.** I can prove S04 caught nothing from
  23 March. A partly blocked funnel still tips, just less, and I cannot date
  the start of that.
- **No per-flag confidence figure.** Severity ranks the rows; it is not a
  probability, and I did not want to publish a number I could not defend.
- **`report.html` is not converted to PDF here**, to avoid a dependency. It
  prints to A4 from any browser.
