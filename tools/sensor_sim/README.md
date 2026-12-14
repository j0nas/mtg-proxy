# An independent model of the debug sensor

`tests/a2_sheet.py` is the simulator the tests use. This one was written by a reviewer on 2026-12-14
from the logged profiles and a description of the sensor, not from that code, to find what the code's
own model leaves out. A level is clip(spot * (P * gain(x, y) * R(x, y) + offset(x, y)) + noise): the
printed reflectance R, gain and glare (offset) fields of any shape applied before the spot, the spot a
Gaussian core with an optional halo, clipping at the ADC's top (616) after it, and per-reading noise
and head jitter. Each mark's neighbourhood is rasterised at 0.025 mm and blurred by FFT; the sheet lies
on the mat at (X0, Y0), turned and sheared by the machine, stretched as the feed stretches it.

`harness.py` drives the real placement, flatness readings, survey, fit, check and refit
(`driver.check_placement`, `check_flat`, `sensor_registered`) through a sheet, and scores the fit that
would cut against where the marks really lie: `err` is the largest distance, mm, between the two over
the marks' frame, `marks` each mark's line error.

Run from the repository root; each script imports the mtgproxy on `PYTHONPATH`:

```sh
PYTHONPATH=src .venv/bin/python tools/sensor_sim/speck.py
mkdir -p /tmp/sweep && for s in 0 100 200 300 400 500; do
  OUT=/tmp/sweep PYTHONPATH=src .venv/bin/python tools/sensor_sim/sweep.py 100 $s &
done; wait
python3 tools/sensor_sim/summary.py /tmp/sweep
```

- `sweep.py N START`: N random sheets within what must still register (`conds.spec_sheet`: gain x0.45
  to x1.4 by patch, texture, steps, slopes, glare to clipping, faint legs, a slightly lifted corner, the
  pouch's band or sealed border, card art, turned up to 1° and laid within 3 mm), deck box and 3x3
  alternately, through the whole registration. `summary.py DIR` counts passes and refusals and gives
  the passing fits' median, 90th-percentile and worst errors. 600 sheets take about 4 minutes on six
  processes.
- `wrongframe.py N`: the check after the fit given the right fit, one mark's line misfound by 0.75-2 mm
  on either axis, and whole frames shifted, on N in-spec sheets. Every wrong frame must be refused, a
  single misfind naming that mark.
- `missing.py`: a mark or one leg erased; every run must stop.
- `speck.py`, `speck_dark.py`: a speck of print beside a leg on its search row, pale or dark: never cut
  through.
- `border_turn.py`: a sealed pouch's border with the sheet turned -1° to 1°.
- `c4.py`: glare over the square ending 1-3.5 mm past it, and a sharp glare edge across it.
- `glare_sq.py`, `glare_step2.py`, `streak.py`, `sliver.py`: glare spots on the square's edge, glare
  edges along a faint leg, unprinted nozzle streaks: how far off a passing fit lies.
- `edge_cases.py`: everything clipped, everything dark, no marks, a sheet laid past the sensor's reach.
