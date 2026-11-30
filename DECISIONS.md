# Decisions

> Hussain Wajdawala — Ridgeline Schools Weather Network review
>
> **This file is to be written by hand, in my own words, before submission.**
> The working notes behind it are in `../evidence-for-decisions.md`, which is
> deliberately kept outside this repository.

## 1. The visit
First visit revealed the S06 where clock ran 6 hours behind UTC from 24 march 10:10 and still wrong on the last day of pack. Its own gps receiver proves that: 
Accross 430 NMEA sentences the logger's timestamp and the GPRMC payload had differ by 21,599 sec. The maintainance log on that day states that "The clock showed the right time on the screen so i left it",  it showed local time. Why S06 and not S07: S06 is live, which spoils all seven columns, and takes five minutes with nothing carried to site. S07's anemometer reads 0.24× true wind, but that's one column and needs its calibration constant brought along, so it can't be closed inside the hour. First thing the technician checks: logger clock against GPS time, on the screen, before touching anything.

## 2. My least certain call
- S02's pressure, +8.3 hPa from 22 march.
- Board swapped 21 march, log says "Didn't calibrate".
- Accross that step network rose to 4.6 hPa and S02 rose 12.6.
- the science teacher thought the old board was the wrong one — the data says the opposite.
- Settles it: one reading from a calibrated reference barometer standing at S02.
- a single fixed offset assumes the sensor never drifted across those three weeks, and nothing in the pack proves that.

## 3. Where the AI was wrong
- Irradiance grouped by UTC calendar day → all eight stations "peaked 30 minutes early." Noticed because eight independent loggers cannot fail identically, so may be the bug was in the binnings and not in the stations.
- Changepoint split chosen by largest median difference → lands on a degenerate boundary, not the real step. A unit test on [0]*15 + [10]*15 + [20]*15 caught it.

## 4. Next year
- Keep: symptoms and causes separated, so one fault is one row.
- Add: rank by whether anyone can act, and alert only on changes, never standing differences.
- Drop: expecting anyone to read every flag.
- Refuse to automate: applying a correction factor to stored data, and choosing which station gets the visit.

## 5. By hand
The exams ran into the deadline so i couldn't do this question properly, but roughly what utc time the sun is highest at S04 on 20 March 2025, worked out without code or AI, with the working shown, and why it is useful here. 