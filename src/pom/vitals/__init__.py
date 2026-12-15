"""The vitals: a small record of the Pi's memory, the oracle's count and the microphone's stream, kept over months so a trend can be seen.

It runs on a timer of its own (pom-vitals.timer), apart from the Printer, so it goes on recording when the Printer is stuck, deaf or stopped.

    VitalsTaker      takes one VitalsReading from the system
    VitalsKeeper     keeps the readings, one file a month, and drops the oldest
    VitalsTrend      turns readings into the table a person reads, one row a day
"""
