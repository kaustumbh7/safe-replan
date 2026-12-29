# What broke in live runs

All with `gemini-3.5-flash-lite`. In each case nothing was published.

## 1. The handoff lost the session ids

The assess agent writes prose, and a second call turns it into a diagnosis. The prose said "Sunday 2027-03-07", so the diagnosis cited dates where ids belong, and the id check stopped the run:

`diagnosis cites sessions that do not exist: ['2027-03-07']`

Repeating that step 6 times: 3 failed this way, 1 passed, 2 hit API errors (503, 429). The structuring call now also gets the session table. Repeating it 6 times again: 5 passed, 1 hit a 503.

## 2. The validator rejected a planner that did what it was told

The planner was told to cut the week's load by at least 10. It cut exactly 10 and was rejected on its last attempt:

`load 359 is over the limit of 359; cut at least 0`

The real limit was 358.8. The code compared exact numbers but showed rounded ones. It now compares the same whole numbers it shows. There is a regression test, which fails on the old code. Trace, copied from that run's console output: `samples/before-rounding-fix/`.

## 3. The planner left the plan alone three times

It declined the athlete's risky request, then returned no edits on all 3 attempts, although the untouched plan broke the limits. The prompt never said an untouched plan could fail. It does now, and the next 2 runs of that scenario published, after 3 and 2 attempts. Two runs is a small sample. Trace: `samples/before-instruction-fix/`.
