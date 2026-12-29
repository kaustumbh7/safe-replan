# Safe replan

An athlete misses a session or gets hurt. This proposes a changed training plan, checks it in code, and publishes a calendar only after the athlete approves. All athlete data here is made up.

| Step | Done by | Output |
|---|---|---|
| Assess | model, with 3 read-only tools | structured diagnosis citing session ids |
| Plan | model | edits to existing sessions |
| Validate | plain code (`rules.py`) | exact list of broken rules |
| Review | model | does it respect what the athlete said, and is the message true |
| Approve | the athlete | approval tied to this exact plan |
| Publish | plain code | `plan.ics` and a before/after `plan.html` |

A rejection by the validator or reviewer goes back to the planner. They share 3 attempts. If those run out, or anything errors, nothing is published and the original plan stays.

## See it work

Open the published pages: [missed long run](https://kaustumbh7.github.io/safe-replan/samples/missed_long_run/plan.html) and [shin pain near a race](https://kaustumbh7.github.io/safe-replan/samples/shin_pain_near_race/plan.html).

In the first one, the athlete missed Sunday's long run and asked to squeeze it in on Thursday. From the [saved trace](samples/missed_long_run/trace.json):

| Attempt | What the planner did | Result |
|---|---|---|
| 1 | Changed nothing | Rejected: week was 23 over the load limit, and two long runs were too long |
| 2 | Shortened four runs | Rejected: second week still 1 over the limit |
| 3 | Took 2 more minutes off the last long run | Passed the checks and the review, then published |

The missed run was not added back. Sunday's long run went from 120 to 110 minutes, and the next one from 125 to 118.

## Run

```sh
uv run pytest                       # offline, no key needed
echo "GEMINI_API_KEY=..." > .env
uv run --env-file .env python workflow.py scenarios/missed_long_run.json
uv run --env-file .env python workflow.py scenarios/shin_pain_near_race.json
```

It asks before publishing. `--yes` skips the question for demos. The committed samples used `--yes`.

## Choices

- **The model cannot switch safety off.** A keyword check on the athlete's note turns the pain rule on even if the model misses it.
- **Limits are assumptions.** The numbers in `Limits` are adjustable product defaults, not medical facts. A coach should set them.
- **The race is the athlete's call.** No agent can move or cancel it. When pain is reported, the page says the plan does not clear them to race.

## What broke

See [FAILURES.md](FAILURES.md). `samples/` has two successful live runs and two failed ones.
