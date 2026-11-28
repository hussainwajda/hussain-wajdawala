#!/usr/bin/env python3
"""Write report.html: one page for the network coordinator.

    python3 make_report.py /path/to/ridgeline_data_pack

The reader is a retired teacher who has to decide two things on Monday and is
not a data person. So the two answers come first, in words, and the evidence
comes after. Nothing on the page says "threshold", "z-score" or "anomaly".

The grid is marked with shapes as well as colour, because this will be printed
on a school printer in black and white.
"""

from __future__ import annotations

import html
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from qc.channels import classify  # noqa: E402
from qc.loader import load_pack  # noqa: E402
from qc.pipeline import run as run_checks  # noqa: E402

FRIENDLY = {
    "temp": "Temperature", "humidity": "Humidity", "pressure": "Pressure",
    "wind_speed": "Wind speed", "wind_dir": "Wind direction",
    "rain": "Rain", "irradiance": "Sunlight",
}
USE, FIX, DROP, NONE = "use", "fix", "drop", "none"
MARK = {USE: "●", FIX: "◐", DROP: "○", NONE: "·"}
WORD = {USE: "Fine to use", FIX: "Use once corrected",
        DROP: "Leave out for the dates shown", NONE: "No data"}


WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven",
         "eight", "nine", "ten", "eleven", "twelve")


def number_word(n: int) -> str:
    """Small numbers read better spelled out in a sentence."""
    return WORDS[n] if 0 <= n < len(WORDS) else str(n)


def _open(part: str) -> str:
    """Start a sentence with a capital, unless the first word is a filename."""
    first = part.split(" ", 1)[0]
    if "." in first or first.endswith(".csv"):
        return part
    return part[0].upper() + part[1:] if part else part


def plain(text: str, limit: int = 240) -> str:
    """First sentence or two of a note, for a reader in a hurry."""
    parts = [p.strip() for p in text.replace("; ", ". ").split(". ") if p.strip()]
    out = []
    for part in parts:
        if out and sum(len(x) for x in out) + len(part) > limit:
            break
        out.append(_open(part).rstrip("."))
    return ". ".join(out) + "." if out else ""


def build(pack_root: str, out_path: str) -> str:
    pack = load_pack(pack_root)
    flags = run_checks(pack)

    stations = sorted(pack.data)
    kinds, columns = [], {}
    for sid in stations:
        for c in pack.data[sid].channels:
            ch = classify(c)
            if ch and ch.kind not in columns:
                columns[ch.kind] = c
                kinds.append(ch.kind)
    kinds.sort(key=lambda k: list(FRIENDLY).index(k) if k in FRIENDLY else 99)

    times = [t for sid in stations for t in (pack.data[sid].unique_times() or [])]
    first, last = min(times), max(times)
    span_days = max(1, (last - first).days + 1)

    # --- the grid -----------------------------------------------------------
    grid = {(s, k): USE for s in stations for k in kinds}
    lost = defaultdict(float)          # days affected, per cell
    rank = {USE: 0, NONE: 1, FIX: 2, DROP: 3}
    # Findings that are a handful of scattered readings rather than a stretch
    # of time. Charging the whole span against the station would say S03's
    # temperature is unusable for 37 days when four readings are affected.
    POINTWISE = {"bounds.spike"}
    step_days = {s: ((pack.data[s].interval() or timedelta(minutes=10))
                     .total_seconds() / 86400.0) for s in stations}
    for f in flags:
        kind = (classify(f.channel).kind if classify(f.channel) else None)
        targets = kinds if f.channel == "all" else ([kind] if kind else [])
        if f.channel == "metadata":
            targets = []
        if f.check in POINTWISE:
            days = f.evidence.get("n", 1) * step_days[f.station_id]
        elif f.start and f.end:
            days = (f.end - f.start).total_seconds() / 86400.0
        else:
            days = span_days
        want = {"exclude": DROP, "correct": FIX}.get(f.action)
        if f.action == "keep" and f.issue == "no data":
            want = NONE
        if want is None:
            continue
        for k in targets:
            cell = grid[(f.station_id, k)]
            if rank[want] > rank[cell]:
                grid[(f.station_id, k)] = want
            if want in (DROP, NONE):
                lost[(f.station_id, k)] += days

    # --- where to send the technician --------------------------------------
    # Still broken at the end of the record, affecting the most channels,
    # ranked by how much of the station it costs. A fault that has already
    # stopped, or that the volunteers have already fixed, does not need a
    # visit however bad it was.
    def ongoing(f):
        return f.end is not None and (last - f.end) < timedelta(days=2)

    def breadth(f):
        return len(kinds) if f.channel == "all" else 1

    live = [f for f in flags if ongoing(f) and f.action in ("exclude", "correct")]
    # Widest first; then data that cannot be recovered in the office ahead of
    # data that can, because an exclusion is a hole in the summary for good.
    live.sort(key=lambda f: (-breadth(f), f.action != "exclude", -f.severity))
    visit = live[0] if live else None
    runner_up = next((f for f in live[1:]
                      if f.station_id != (visit.station_id if visit else None)), None)

    clean = [s for s in stations
             if not any(f.station_id == s and f.action != "keep" for f in flags)]

    office = []
    for f in flags:
        if f.action != "correct":
            continue
        kind = classify(f.channel).kind if classify(f.channel) else None
        what = ("clock" if "clock" in f.issue else
                "position on the station list" if f.channel == "metadata" else
                "repeated day" if "repeated" in f.issue else
                FRIENDLY.get(kind, f.channel).lower())
        office.append((f.station_id, f"{f.station_id}&#8217;s {what}"))
    office = [text for _, text in sorted(office)]
    office_list = (", ".join(office[:-1]) + " and " + office[-1]
                   if len(office) > 1 else (office[0] if office else ""))

    # --- page ---------------------------------------------------------------
    def esc(x):
        return html.escape(str(x))

    rows = []
    for s in stations:
        cells = []
        for k in kinds:
            st = grid[(s, k)]
            d = lost.get((s, k), 0)
            extra = (f"<em>{d:.0f}d</em>" if st in (DROP, NONE) and d >= 1 else "")
            cells.append(f'<td class="{st}" title="{esc(WORD[st])}">'
                         f'{MARK[st]}{extra}</td>')
        name = pack.stations[s].name if s in pack.stations else ""
        cells = "".join(cells)
        rows.append(f'<tr><th>{esc(s)}<span>{esc(name)}</span></th>{cells}</tr>')

    problems = []
    for f in sorted(flags, key=lambda f: (-f.severity, f.station_id)):
        when = (f"{f.start:%d %b} – {f.end:%d %b}" if f.start and f.end
                and f.start.date() != f.end.date()
                else (f"{f.start:%d %b}" if f.start else "whole period"))
        what = FRIENDLY.get(classify(f.channel).kind, None) if classify(f.channel) \
            else ("Everything" if f.channel == "all" else "Station details")
        problems.append(
            f'<tr><td class="w">{esc(f.station_id)}</td>'
            f'<td class="w">{esc(what or f.channel)}</td>'
            f'<td class="w">{esc(when)}</td>'
            f'<td class="a {f.action}">{esc(f.action)}</td>'
            f'<td>{esc(plain(f.note, 165))}</td></tr>')

    def sentence(f):
        return esc(plain(f.note, 150)) if f else ""

    visit_block = ""
    if visit:
        st = pack.stations.get(visit.station_id)
        visit_block = f"""
        <p><strong>{esc(visit.station_id)}
        {esc(st.name if st else "")}</strong> — {esc(visit.issue)}.
        It is the only fault still running at the end of the record that spoils
        <em>every</em> column rather than one, and it is the one that can be
        put right inside the hour.</p>
        <ol>
          <li><strong>First, before touching anything:</strong> write down what
          the logger's screen says the time is, and what the GPS screen says.
          That single comparison confirms the fault and proves the fix.</li>
          <li>Set the logger clock to UTC, not local time, and turn on GPS time
          sync if the logger offers it. The clock was last set from the screen
          after a battery change, and the screen shows local time.</li>
          <li>Check the backup battery, since the clock only came adrift
          because the main battery went flat and the logger restarted.</li>
          <li>Leave the old data alone. It is recoverable in the office by
          adding {esc(number_word(abs(int(visit.evidence.get("correction_hours", 0)))))}
          hours;
          what the visit has to stop is the next six weeks going the same way.</li>
        </ol>"""
        if runner_up:
            rs = pack.stations.get(runner_up.station_id)
            visit_block += f"""
        <p class="runner"><strong>Not {esc(runner_up.station_id)}
        {esc(rs.name if rs else "")}</strong>, although its
        {esc(runner_up.issue.split(" steps")[0])} is also still wrong. That
        fault costs one column instead of all of them, and putting it right
        needs a figure or a part that nobody has on hand yet. Order that now
        and make it the visit after.</p>"""

    uncertain = [f for f in flags if f.action == "correct"
                 and f.check in ("network.step",)]
    unsure = ""
    if uncertain:
        u = uncertain[0]
        unsure = f"""<p><strong>{esc(u.station_id)}'s
        {esc(FRIENDLY.get(classify(u.channel).kind, u.channel).lower())}.</strong>
        I am confident the reading changed and by how much, because the station
        matched its neighbours closely for weeks beforehand. I am less confident
        that subtracting one fixed figure is right for the whole period, since
        nobody has checked the instrument since. One reading against a known-good
        barometer would settle it.</p>"""

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Ridgeline network data review</title>
<style>
  @page {{ size: A4 portrait; margin: 14mm 15mm; }}
  :root {{
    --ink: #1a1a1a; --soft: #5c5c5c; --rule: #d6d2cc; --paper: #fdfcfa;
    --use: #2f6b4f; --fix: #9a6a12; --drop: #a33327; --none: #8a8a8a;
    --wash-use: #e8f0ea; --wash-fix: #faf0dd; --wash-drop: #f8e6e3;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--paper); color: var(--ink);
    font: 9.3pt/1.45 "Iowan Old Style", Georgia, "Times New Roman", serif;
    -webkit-print-color-adjust: exact; print-color-adjust: exact;
  }}
  .sheet {{ max-width: 180mm; margin: 0 auto; padding: 10mm 0; }}
  header {{ border-bottom: 2px solid var(--ink); padding-bottom: 5px; }}
  h1 {{ font-size: 15pt; margin: 0; letter-spacing: -.1px; }}
  .sub {{ color: var(--soft); font-size: 8.4pt; margin-top: 2px; }}
  h2 {{
    font: 600 8pt/1 ui-sans-serif, system-ui, sans-serif;
    text-transform: uppercase; letter-spacing: .09em; color: var(--soft);
    margin: 13px 0 5px; padding-bottom: 3px; border-bottom: 1px solid var(--rule);
  }}
  p {{ margin: 0 0 6px; }}
  .answers {{ display: grid; grid-template-columns: 1fr 1fr; gap: 0 18px; }}
  .answers > div {{ min-width: 0; }}
  ol {{ margin: 4px 0 0 16px; padding: 0; }}
  ol li {{ margin-bottom: 3px; }}
  .runner {{ color: var(--soft); margin-top: 6px; }}
  table {{ border-collapse: collapse; width: 100%; }}
  .grid th, .grid td {{ border: 1px solid var(--rule); padding: 2px 3px; }}
  .grid thead th {{
    font: 600 7.4pt/1.15 ui-sans-serif, system-ui, sans-serif;
    color: var(--soft); text-align: center; vertical-align: bottom;
    border: 0; border-bottom: 1px solid var(--rule);
  }}
  .grid tbody th {{
    text-align: left; font-weight: 600; font-size: 8.4pt; white-space: nowrap;
    border-left: 0;
  }}
  .grid tbody th span {{
    display: block; font-weight: 400; font-size: 7.2pt; color: var(--soft);
  }}
  .grid td {{ text-align: center; font-size: 11pt; line-height: 1.1; }}
  .grid td em {{ display: block; font: 400 6.4pt/1 sans-serif; font-style: normal; }}
  td.use  {{ color: var(--use);  background: var(--wash-use); }}
  td.fix  {{ color: var(--fix);  background: var(--wash-fix); }}
  td.drop {{ color: var(--drop); background: var(--wash-drop); }}
  td.none {{ color: var(--none); background: #f0efed; }}
  .key {{ font-size: 7.6pt; color: var(--soft); margin-top: 4px; }}
  .key b {{ font-weight: 400; }}
  .key .use {{ color: var(--use); }} .key .fix {{ color: var(--fix); }}
  .key .drop {{ color: var(--drop); }} .key .none {{ color: var(--none); }}
  .list td {{ border-bottom: 1px solid var(--rule); padding: 3px 5px 3px 0;
              vertical-align: top; font-size: 8.1pt; }}
  .list td.w {{ white-space: nowrap; }}
  .list td.a {{ font: 600 7.3pt ui-sans-serif, system-ui, sans-serif;
                text-transform: uppercase; letter-spacing: .04em; }}
  .list td.exclude {{ color: var(--drop); }}
  .list td.correct {{ color: var(--fix); }}
  .list td.keep {{ color: var(--use); }}
  footer {{ margin-top: 11px; padding-top: 5px; border-top: 1px solid var(--rule);
            color: var(--soft); font-size: 7.6pt; }}
  @media print {{ .sheet {{ padding: 0; max-width: none; }} }}
</style></head>
<body><div class="sheet">

<header>
  <h1>Ridgeline Schools Weather Network — data review</h1>
  <div class="sub">{first:%d %B} to {last:%d %B %Y} · {len(stations)} stations ·
    {len(flags)} problems found · prepared for the network coordinator</div>
</header>

<h2>The two decisions</h2>
<div class="answers">
  <div>
    <p><strong>What can go in the spring summary.</strong>
    Most of it. {esc(", ".join(clean)) if clean else "No station"} came through
    the six weeks with nothing wrong at all. Everywhere else, the problems are
    confined to one column or one stretch of dates, so the sensible thing is to
    leave out the marked periods rather than drop any station entirely — the
    table below says which. {number_word(len(office)).capitalize()} things must
    be put right before the figures are used, and all of them are office work rather than field work:
    {office_list}.</p>
    <p>Rain and wind need the most care. S04's gauge caught nothing for ten
    days and then emptied itself in half an hour, so its spring rainfall total
    is <em>meaningless</em> unless those dates come out. S07's wind has been
    far too low since late March and cannot be rescued by arithmetic.</p>
  </div>
  <div>
    <p><strong>Where to send the technician.</strong></p>
    {visit_block}
  </div>
</div>

<h2>Station by station</h2>
<table class="grid">
  <thead><tr><th></th>
    {"".join(f"<th>{esc(FRIENDLY.get(k, k))}</th>" for k in kinds)}
  </tr></thead>
  <tbody>{"".join(rows)}</tbody>
</table>
<div class="key">
  <b class="use">●</b> fine to use &nbsp;
  <b class="fix">◐</b> use once corrected in the office &nbsp;
  <b class="drop">○</b> leave out the dates listed below &nbsp;
  <b class="none">·</b> no data recorded &nbsp;·&nbsp;
  the small number is roughly how many days are affected.
</div>

<h2>Every problem found, and what to do with it</h2>
<table class="list"><tbody>{"".join(problems)}</tbody></table>

<h2>What I am least sure of</h2>
{unsure}
<p><strong>When S04's rain gauge first blocked.</strong> I can show it was
catching nothing from 23 March, because the other seven stations recorded
30 mm and it recorded 0.2 mm. I cannot tell when the leaves first started
cutting the catch rather than stopping it, so the days before the 23rd may be
low by an unknown amount rather than simply absent.</p>

<footer>
  Produced by <code>check.py</code> from the logger files, the GPS sentences and
  the station list. The volunteers' maintenance notes were used only to confirm
  what the readings already showed — two of these problems have no note against
  them, and four notes turned out to describe no problem at all.
  Every flagged period and the reasoning behind it is in <code>flags.csv</code>.
</footer>
</div></body></html>
"""
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(page)
    return out_path


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: python3 make_report.py <pack> [out.html]")
    target = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.realpath(__file__)), "report.html")
    print(f"wrote {build(sys.argv[1], target)}")
