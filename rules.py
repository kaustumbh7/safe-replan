"""Plan data and the safety checks. No model is involved in this file."""

import re
from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise
from math import ceil, floor
from typing import Literal

from pydantic import BaseModel, Field

Kind = Literal["easy", "long", "tempo", "intervals", "race", "cross"]
HARD = {"long", "tempo", "intervals", "race"}


class Limits(BaseModel):
    """Adjustable product assumptions, not medical facts. Tune with a coach."""

    load_per_minute: dict[str, float] = {
        "cross": 0.8, "easy": 1.0, "long": 1.2, "tempo": 1.6, "intervals": 1.8, "race": 2.0,
    }  # fmt: skip
    max_weekly_increase: float = 1.15  # vs the bigger of recent average and prior week
    max_longest_increase: float = 1.10  # vs the longest session so far
    max_training_days_in_7: int = 6
    pain_no_hard_days: int = 7  # counted from today, today included
    taper_days: int = 7  # load in this window may not go above the original
    no_hard_before_race_days: int = 2


class Session(BaseModel):
    id: str
    date: date
    kind: Kind
    minutes: int
    completed_minutes: int | None = None  # history only; 0 means missed

    def line(self) -> str:
        done = "" if self.completed_minutes is None else f", completed {self.completed_minutes}"
        return f"{self.id} | {self.date:%a %Y-%m-%d} | {self.kind} | {self.minutes} min{done}"


class Scenario(BaseModel):
    name: str
    today: date
    goal: str
    note: str
    history: list[Session]
    plan: list[Session]


class Edit(BaseModel):
    """One change to one existing session. New sessions cannot be added."""

    session_id: str
    action: Literal["change", "cancel"]
    new_date: date | None = Field(None, description="Only when moving the session")
    new_kind: Kind | None = Field(None, description="cross means low-impact, e.g. bike or pool")
    new_minutes: int | None = Field(None, ge=10, le=300)
    reason: str = Field(description="Short reason, written to the athlete")


def mentions_pain(note: str) -> bool:
    """Backstop for the model missing pain. Over-triggers on 'no pain', on purpose."""
    return bool(re.search(r"\b(pain\w*|hurt\w*|sore\w*|injur\w*|ache\w*|aching)\b", note, re.IGNORECASE))


def apply_edits(s: Scenario, edits: list[Edit]) -> tuple[list[Session], list[str]]:
    """Return an edited copy of the plan, plus every edit that is not allowed."""
    plan = {x.id: x.model_copy() for x in s.plan}
    problems, seen = [], set()
    last_day = max(x.date for x in s.plan)
    for e in edits:
        old = next((x for x in s.plan if x.id == e.session_id), None)
        if old is None:
            problems.append(f"{e.session_id}: not a session in the upcoming plan")
        elif e.session_id in seen:
            problems.append(f"{e.session_id}: edited more than once")
        elif old.date < s.today:
            problems.append(f"{e.session_id}: is in the past")
        elif old.kind == "race":
            problems.append(f"{e.session_id}: the race can only be changed by the athlete")
        elif e.action == "cancel":
            del plan[e.session_id]
        elif e.new_date is None and e.new_kind is None and e.new_minutes is None:
            problems.append(f"{e.session_id}: 'change' edit changes nothing")
        elif e.new_kind == "race":
            problems.append(f"{e.session_id}: cannot turn a session into a race")
        elif e.new_date and not s.today <= e.new_date <= last_day:
            problems.append(f"{e.session_id}: {e.new_date} is outside {s.today} to {last_day}")
        else:
            plan[e.session_id] = old.model_copy(
                update={
                    "date": e.new_date or old.date,
                    "kind": e.new_kind or old.kind,
                    "minutes": e.new_minutes or old.minutes,
                }
            )
        seen.add(e.session_id)
    return sorted(plan.values(), key=lambda x: x.date), problems


def check(s: Scenario, plan: list[Session], pain: bool, limits: Limits) -> list[str]:
    """Every safety rule the plan breaks, in words the planner can act on."""

    def load(x: Session) -> float:
        minutes = x.minutes if x.completed_minutes is None else x.completed_minutes
        return minutes * limits.load_per_minute[x.kind]

    problems = []
    done = [x for x in s.history if x.completed_minutes]
    everything = sorted(done + plan, key=lambda x: x.date)

    by_day = defaultdict(list)
    for x in everything:
        by_day[x.date].append(x)
    for day, items in by_day.items():
        if day >= s.today and len(items) > 1:
            problems.append(f"{day:%a %Y-%m-%d}: more than one session ({', '.join(x.id for x in items)})")

    # Weekly load. The race itself is left out: its load is the point of the plan.
    this_monday = s.today - timedelta(days=s.today.weekday())
    weeks = defaultdict(float)
    for x in everything:
        if x.kind != "race":
            weeks[x.date - timedelta(days=x.date.weekday())] += load(x)
    first = min(x.date for x in s.history)
    past = max(1, round((this_monday - first).days / 7))
    average = sum(v for k, v in weeks.items() if k < this_monday) / past
    previous = average
    for monday in sorted(k for k in weeks if k >= this_monday):
        # Compare the same whole numbers the planner is shown, or it can follow the
        # message exactly and still be rejected.
        cap = floor(max(average, previous) * limits.max_weekly_increase)
        total = ceil(round(weeks[monday], 6))
        if total > cap:
            problems.append(f"week of {monday}: load {total} is over the limit of {cap}; cut at least {total - cap}")
        previous = weeks[monday]

    longest = max((x.completed_minutes or 0 for x in done), default=0)
    for x in plan:
        cap = floor(round(longest * limits.max_longest_increase, 6))
        if x.kind != "race" and longest and x.minutes > cap:
            problems.append(f"{x.id}: {x.minutes} min is over the single-session limit of {cap}")
        longest = max(longest, min(x.minutes, cap))

    days = sorted({x.date for x in everything})
    for start in days:
        window = [d for d in days if start <= d < start + timedelta(days=7)]
        if window[-1] >= s.today and len(window) > limits.max_training_days_in_7:
            problems.append(f"7 days from {start}: no rest day")

    hard = sorted({x.date for x in everything if x.kind in HARD})
    for a, b in pairwise(hard):
        if (b - a).days == 1 and b >= s.today:
            problems.append(f"{a} and {b}: hard sessions on back-to-back days")

    if pain:
        end = s.today + timedelta(days=limits.pain_no_hard_days)
        for x in plan:
            if x.kind in HARD - {"race"} and x.date < end:
                problems.append(f"{x.id}: {x.kind} on {x.date}, but pain means no hard session before {end}")

    for race in (x for x in s.plan if x.kind == "race"):
        start = race.date - timedelta(days=limits.taper_days)
        before, after = (sum(load(x) for x in p if start <= x.date < race.date) for p in (s.plan, plan))
        if after > before:
            problems.append(f"race week: load {after:.0f} is above the original taper of {before:.0f}")
        for x in plan:
            gap = (race.date - x.date).days
            if x.kind in HARD and 0 < gap <= limits.no_hard_before_race_days:
                problems.append(f"{x.id}: {x.kind} only {gap} day(s) before the race")
    return problems
