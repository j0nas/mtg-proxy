# Replaying the logged a2 registrations

Every cut writes a session log to `output/cut/*.session.jsonl` with each debug-sensor (a2) reading it
took. These scripts run the registration code again on what those loads read, to see what a change to
the survey or the check after it would have done to sheets that really went through the Cameo. They
read the logs and print; nothing here talks to the Cameo or writes to `data/`.

Run them from the repository root with the project's Python:

```sh
.venv/bin/python tools/replay/model_replay.py --check --json /tmp/new.json
.venv/bin/python tools/replay/model_replay.py --check --code ../old-checkout --json /tmp/old.json
.venv/bin/python tools/replay/summary.py /tmp/new.json /tmp/old.json
```

`model_replay.py` fits a profile to every row the logged survey read across a mark: paper whose level
runs in a line, ink a share of it, and the mark between them seen through a Gaussian spot, fitted to
every reading of that load on or near the row (the survey's, the check's, the placement's, the quiet
points). The survey then reads those profiles. With `--check` it also runs the check after the fit
(`driver.check_a2`) and, where that passes, the fit the job would be cut through. The check measures
each mark at places the logs never read (away from the survey's rows, and past each leg's end): there
the replay takes the mark to be straight, the nearest row's profile slid along the mark in the logged
fit's direction, with blank paper past a leg's end. So the replay tests that a right fit passes and
where it cuts, not what a speck, a streak or glare at those places would do; `tools/sensor_sim` is for
that. `--code DIR` replays another checkout's survey (a `git worktree` or `git archive` of an older
commit): on the code that ran on each load it reproduces the logged fits to 0.017 mm (median), the
replay's own error. `--runs a,b` replays only the runs whose names hold `a` or `b`, and prints each.

`survey_all.py` answers each reading from the readings the load logged, exactly or between two logged
readings close by, and nothing elsewhere. On the code that ran on a load it reproduces the logged fit
exactly; code that reads where the logs didn't gets `None` there.

`summary.py` prints how far the replayed fits moved from the logged ones (median, 90th percentile,
worst) for the runs that cut and those that didn't, the check's verdicts and the readings it took, and
with a second file how much the two replays differ, the fit each would cut through included.

`logload.py` reads a session log: its events, and every reading before the first fit in the mat's
frame.
