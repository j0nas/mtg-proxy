# Faster sensor readings

Each sensor reading could take about a third less time by waiting for the Cameo's own "stopped"
event instead of asking it. It needs one supervised run at the Cameo before it can be trusted.

Jonas is at the Cameo for this. He does the physical steps: loading a sheet, watching the head. Give
him plain instructions, one step at a time.

## What we know (measured 2026-12-14)

Registration on the debug sensor (a2) takes about 200 readings a sheet. Each reading costs about
0.21 s in the session logs in `output/cut/`, over Bluetooth and on the older logs alike. Of that, the
sensor's own read (`a2`) is about 60 ms. The rest is the move and waiting for it:

1. `g9` moves the head (no reply), `reading.DebugSensor.sense`.
2. `Session.wait_ready` asks for the status (`ESC 5`) every `SENSE_POLL_S` until it answers `0`
   (ready). Each ask is a Bluetooth round trip.
3. `a2` reads the sensor.

The firmware also sends events on its own: `1` when the head starts moving and `0` when it stops.
They are the `event` lines in the session logs, and the stop event often comes before the status
poll's answer. Waiting for that event, or sending `a2` straight after the move if the firmware only
runs it once the move is done, saves at least one round trip a reading.

## The risk

"Ready" is not "done" (general lessons in `docs/lessons.md`): the Cameo has answered ready while
work was still arriving. A reading taken while the head still moves lands somewhere else. If every
reading lags the same way, every mark shifts alike. The check after the fit compares marks with
each other, so it can't see a shift they all share. Only a comparison of absolute positions, or a
test cut, shows it.

## Steps

1. Offline, from the session logs (`tools/replay/logload.py` reads them): after each `g9`, does a
   stop event (`0`) arrive before the status poll's `0`? How often, and how much earlier? Is one
   ever missing or out of order? If the events aren't reliable, stop here and write down why.
2. Build the faster wait behind a setting that is off by default. If the event doesn't come within
   a short timeout, fall back to polling. Test it with a fake transport that sends events on time,
   late, twice and never.
3. At the Cameo, on a printed sheet Jonas doesn't mind losing (or the test sheet with its gauges),
   with nothing cut: register the same load twice without unloading it, once with polling and once
   with the faster wait. Then do it again with the head approaching the marks from the other side.
   The fitted mark positions must agree within 0.02 mm, and readings at the same point must agree
   within the sensor's noise (2-7 levels).
4. If that holds, make the faster wait the default. Record the timings and the comparison in
   `docs/lessons.md` and the README, then delete this file. That also removes the reminder from the
   `mtg-proxy` menu.

Never cut through a fit registered with the faster wait before step 3 has passed.
