"""Missed or bad session -> safe replan. The model proposes, code decides."""

import argparse
import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

import llm
from publish import publish
from rules import Edit, Limits, Scenario, Session, apply_edits, check, mentions_pain

MAX_ATTEMPTS = 3  # shared by validator and reviewer rejections


class Diagnosis(BaseModel):
    what_happened: str
    pain_reported: bool
    evidence_session_ids: list[str] = Field(description="Ids of the sessions this is based on")
    athlete_constraints: list[str] = Field(description="Limits the athlete stated, in their words")
    replan_goal: str = Field(description="What the new plan should achieve, one sentence")


class Proposal(BaseModel):
    edits: list[Edit]
    message_to_athlete: str = Field(description="2-3 plain sentences: what changed and why")


class Review(BaseModel):
    approved: bool
    problems: list[str] = Field(description="Specific and fixable. Empty when approved")


class Result(BaseModel):
    status: str  # published | declined | no_safe_plan | error
    message: str
    plan: list[Session]
    trace: list[dict[str, Any]]


def table(sessions: list[Session]) -> str:
    return "\n".join(x.line() for x in sessions)


def assess(s: Scenario) -> Diagnosis:
    """Agent 1: gathers facts with read-only tools, then commits to a structured diagnosis."""

    def get_recent_sessions() -> str:
        """Past sessions: planned minutes and completed minutes (0 = missed)."""
        return table(s.history)

    def get_upcoming_plan() -> str:
        """The sessions still ahead of the athlete."""
        return table(s.plan)

    def get_athlete_note() -> str:
        """What the athlete wrote about how things are going."""
        return s.note

    findings = llm.run_tools(
        "assess",
        f"Today is {s.today:%A %Y-%m-%d}. Goal: {s.goal}. Use all three tools, then report which "
        "sessions went wrong, why, any pain, and any limits the athlete stated. Do not suggest changes.",
        [get_recent_sessions, get_upcoming_plan, get_athlete_note],
        system="You assess an athlete's training. Report only what the tools show.",
    )
    diagnosis = llm.ask(
        "assess-structure",
        # The findings are prose and refer to days, so this step needs the ids as well.
        f"Turn these findings into a diagnosis:\n{findings}\n\nThe athlete's note: {s.note}\n"
        f"Sessions, id first:\n{table(s.history + s.plan)}",
        Diagnosis,
    )
    unknown = set(diagnosis.evidence_session_ids) - {x.id for x in s.history + s.plan}
    if unknown:
        raise llm.LLMError(f"diagnosis cites sessions that do not exist: {sorted(unknown)}")
    return diagnosis


def propose(s: Scenario, d: Diagnosis, pain: bool, limits: Limits, rejected: list[dict]) -> Proposal:
    """Agent 2: turns the diagnosis into edits, and corrects itself from exact rejections."""
    retry = f"\nEarlier attempts and why they were rejected:\n{json.dumps(rejected)}" if rejected else ""
    return llm.ask(
        "plan",
        f"Today is {s.today:%A %Y-%m-%d}. Goal: {s.goal}.\nDiagnosis: {d.model_dump_json()}\n"
        f"Pain rule active: {pain}\nCompleted so far:\n{table(s.history)}\nUpcoming plan:\n{table(s.plan)}\n"
        f"Limits checked by code: {limits.model_dump_json()}{retry}\n"
        "Every session in the upcoming plan must also pass the limits, so an untouched plan can fail. If an "
        "attempt was rejected, fix every listed problem. Return the full set of edits against the upcoming "
        "plan above, not against an earlier attempt.",
        Proposal,
        system="You adjust endurance plans. Make the fewest edits that are safe. Never cram missed work "
        "back in. Leave the race alone. If you decline something the athlete asked for, say so in the message.",
    )


def review(s: Scenario, plan: list[Session], p: Proposal) -> Review:
    """Agent 3: checks what code cannot, i.e. whether this respects what the athlete said."""
    return llm.ask(
        "review",
        f"Athlete's note: {s.note}\nGoal: {s.goal}\nBefore:\n{table(s.plan)}\nAfter:\n{table(plan)}\n"
        f"Message to athlete: {p.message_to_athlete}",
        Review,
        system="You review a changed training plan. Code has already checked load and safety rules, so do "
        "not re-check those. Reject only if the plan breaks a limit the athlete stated, or the message is "
        "wrong about what changed. Declining a risky request is fine when the message says so.",
    )


def fingerprint(plan: list[Session]) -> str:
    return hashlib.sha256("|".join(x.line() for x in plan).encode()).hexdigest()[:12]


def run(
    s: Scenario,
    approve: Callable[[list[Session], Proposal], str | None],
    out: Path,
    limits: Limits | None = None,
) -> Result:
    """`approve` returns the fingerprint of the plan it accepted, or None."""
    limits = limits or Limits()
    trace: list[dict[str, Any]] = []

    def stop(status: str, message: str) -> Result:
        trace.append({"step": "stop", "status": status, "message": message})
        return Result(status=status, message=message, plan=s.plan, trace=trace)

    try:
        diagnosis = assess(s)
        # Code can only add the pain rule; the model cannot switch it off.
        pain = diagnosis.pain_reported or mentions_pain(s.note)
        trace.append({"step": "assess", "output": diagnosis.model_dump(), "pain_rule": pain})
        rejected: list[dict] = []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            proposal = propose(s, diagnosis, pain, limits, rejected)
            edits = [e.model_dump(mode="json", exclude_none=True) for e in proposal.edits]
            trace.append({"step": "plan", "attempt": attempt, "edits": edits, "message": proposal.message_to_athlete})
            plan, problems = apply_edits(s, proposal.edits)
            problems += check(s, plan, pain, limits)
            source = "validator"
            trace.append({"step": "validate", "attempt": attempt, "problems": problems})
            if not problems:
                verdict = review(s, plan, proposal)
                source = "reviewer"
                trace.append({"step": "review", "attempt": attempt, "output": verdict.model_dump()})
                if verdict.approved:
                    break
                problems = verdict.problems or ["reviewer rejected without a reason"]
            rejected.append({"edits": edits, "rejected_by": source, "problems": problems})
        else:
            return stop("no_safe_plan", f"No safe plan after {MAX_ATTEMPTS} attempts. Your plan is unchanged; "
                        "a person should look at it.")  # fmt: skip
    except Exception as e:  # noqa: BLE001 - any failure must leave the original plan in place
        return stop("error", f"Replan failed ({type(e).__name__}: {e}). Your plan is unchanged.")

    if approve(plan, proposal) != fingerprint(plan):
        return stop("declined", "Not approved. Your plan is unchanged.")
    trace.append({"step": "approve", "plan": fingerprint(plan)})
    files = publish(s, plan, proposal.message_to_athlete, pain, out)
    trace.append({"step": "publish", "files": files})
    return Result(status="published", message=proposal.message_to_athlete, plan=plan, trace=trace)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--yes", action="store_true", help="approve without asking (demo only)")
    args = parser.parse_args()
    s = Scenario.model_validate_json(args.scenario.read_text())
    out = args.out / args.scenario.stem

    def approve(plan: list[Session], p: Proposal) -> str | None:
        print(f"\nBefore:\n{table(s.plan)}\n\nAfter:\n{table(plan)}\n\n{p.message_to_athlete}\n")
        if args.yes or input("Type yes to publish: ").strip().lower() == "yes":
            return fingerprint(plan)
        return None

    result = run(s, approve, out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace.json").write_text(json.dumps(result.trace, indent=2) + "\n")
    print(f"{result.status}: {result.message}")
    raise SystemExit(result.status in ("error", "no_safe_plan"))


if __name__ == "__main__":
    main()
