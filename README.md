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
