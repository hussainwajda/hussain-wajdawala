"""Every threshold the checker uses, in one place, each with its reason.

Thresholds live here rather than inline so that the answer to "why that
number?" is always one file away, and so that running the checker over a
different network means editing one file instead of hunting through the
checks. Nothing here is tuned to the pack I was given: each value is a
statement about instruments or about what a climate summary can tolerate.
"""

# --- severity, used only to rank rows in flags.csv -------------------------
SEV_ALL_CHANNELS = 5   # ongoing, and wrong for every channel at that station
SEV_CHANNEL_LONG = 4   # one channel wrong for a long stretch, still ongoing
SEV_EPISODE = 3        # a bounded episode that has since ended
SEV_METADATA = 2       # wrong description of the station, not of the weather
SEV_INFO = 1           # real, worth knowing, needs no action

# --- Layer 0: structure ----------------------------------------------------
# A climate summary works on daily and monthly means. Losing under an hour
# barely moves either, so sub-hour gaps are counted and summarised rather than
# flagged one by one.
MIN_REPORTABLE_GAP_MIN = 60

# A logger whose clock steps backwards has either been reset or has had a
# block of old records replayed into it. Either way it is never routine.
REPORT_ALL_BACKWARD_STEPS = True

# When stations.csv gives no usable logging interval, infer it from the most
# common gap between consecutive records, but only if that gap dominates.
INTERVAL_INFER_MIN_SHARE = 0.5
