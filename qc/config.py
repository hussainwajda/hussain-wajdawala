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

# --- Layer 1: physical plausibility ---------------------------------------
# A sensor that fails intermittently produces a flickering window rather than
# a clean block. Runs separated by less than this are reported as one problem,
# because they are one problem.
BRIDGE_HOURS = 6

# How far a station's median pressure may sit from the standard-atmosphere
# value for its stated elevation before the elevation or the barometer is
# wrong. Real synoptic swings reach about 40 hPa peak to peak, but they
# average out: a *median* that is 25 hPa off cannot be weather.
PRESSURE_ELEVATION_TOLERANCE_HPA = 25.0

# A spike must jump out and back again. Requiring both legs to break the rate
# limit, in opposite directions, is what separates a bad reading from a real
# and very fast change, which goes one way and stays there.
SPIKE_REQUIRES_RETURN = True

# A spike must also beat this multiple of the station's own 99th-percentile
# reading-to-reading change. Three is enough that ordinary sensor noise never
# reaches it, and low enough that a sensor writing its error code always does.
# The failure mode is deliberately one-sided: a station whose readings are
# already full of spikes raises its own bar and under-reports, rather than
# burying the coordinator in rows.
SPIKE_NOISE_MULTIPLE = 3.0

# --- Layer 2: persistence --------------------------------------------------
# How long a reading may repeat exactly before the sensor is more likely stuck
# than the weather is steady. Across the eight stations in this pack the
# longest honest repeat of any channel is nineteen intervals, a little over
# three hours of steady drizzle, so six hours is about twice the worst honest
# case. Expressed as a duration, not a row count, so a five-minute logger gets
# the same physical threshold rather than twice the sensitivity.
STUCK_HOURS = 6.0

# --- Layer 3a: the GPS receiver --------------------------------------------
# A logger disciplined by GPS should agree with it to the second. A minute of
# disagreement is already far outside anything sync or rounding explains, and
# well under the ten-minute interval, so it cannot be an off-by-one row.
CLOCK_TOLERANCE_S = 60.0

# A sustained offset has to be sustained: a handful of odd sentences is a bad
# receiver, not a wrong clock.
CLOCK_MIN_SENTENCES = 6

# Single-point GPS is good to roughly ten metres. Anything past 150 m is a
# different place, not a worse fix.
POSITION_TOLERANCE_M = 150.0

# GPS height is markedly worse than GPS position, and the geoid correction is
# another source of error, so this is deliberately loose.
ELEVATION_TOLERANCE_M = 50.0

# A receiver whose sentences fail their own checksum this much more often than
# its neighbours has a wiring or antenna problem. Both conditions must hold:
# a multiple of the network, and an absolute rate worth a technician's time.
CHECKSUM_NETWORK_MULTIPLE = 4.0
CHECKSUM_MIN_RATE = 0.015

# --- Layer 4: comparison with the rest of the network ----------------------
# Fewer stations than this and there is no majority to be the reference.
NETWORK_MIN_STATIONS = 4
# A step has to hold for this many days before it is a fault and not weather.
NETWORK_MIN_DAYS = 4

# The smallest change in a station's standing against its neighbours worth
# reporting. These are set from the day-to-day scatter the network actually
# shows once height has been allowed for: comfortably above the noise, well
# below any of the faults in the pack. Multiplicative channels are in natural
# logs, so 0.25 is about a quarter either way.
NETWORK_STEP = {
    "temp": 1.5,          # degC
    "pressure": 2.0,      # hPa, after reduction to sea level
    "humidity": 8.0,      # %
    "wind_speed": 0.25,   # log ratio
    "irradiance": 0.20,   # log ratio
}

# Rain is compared by accumulation over a window, because any single interval
# is almost always zero at every station.
RAIN_WINDOW_DAYS = 7
RAIN_MIN_NETWORK_MM = 10.0    # below this there is nothing to have missed
RAIN_BLOCKED_RATIO = 0.15     # catching under a seventh of the network
