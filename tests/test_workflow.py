"""Offline tests: agents are stubbed, everything else is the real code."""

import re
from datetime import date
from pathlib import Path

import pytest

import workflow as w
from rules import Edit, Limits, Scenario, apply_edits, check, mentions_pain

ROOT = Path(__file__).parent.parent / "scenarios"


def load(name):
    return Scenario.model_validate_json((ROOT / f"{name}.json").read_text())


@pytest.fixture
def missed():
    return load("missed_long_run")


@pytest.fixture
def shin():
    return load("shin_pain_near_race")


def edit(id, action="change", **kw):
    return Edit(session_id=id, action=action, reason="test", **kw)


SAFE_MISSED = [edit("p2", new_kind="easy"), edit("p4", new_minutes=105), edit("p9", new_minutes=100)]
SAFE_SHIN = [
    edit("p1", "cancel"),
    edit("p2", new_kind="cross"),
    edit("p3", new_kind="cross"),
    edit("p4", new_kind="cross", new_minutes=50),
    edit("p5", new_kind="cross"),
]


def problems(s, edits, pain=False):
    plan, bad = apply_edits(s, edits)
    return " / ".join(bad + check(s, plan, pain, Limits()))


def test_safe_plans_pass(missed, shin):
    assert problems(missed, SAFE_MISSED) == ""
    assert problems(shin, SAFE_SHIN, pain=True) == ""


def test_doing_nothing_after_a_missed_long_run_is_not_safe(missed):
    found = problems(missed, [])
    assert "over the limit" in found and "single-session limit" in found


def test_cutting_exactly_what_the_message_asks_is_enough(missed):
    # Regression: a live run was told "load 359 is over the limit of 359; cut at least 0".
    base = [edit("p4", new_minutes=110), edit("p9", new_minutes=100)]
    cut = int(re.search(r"2027-03-08.*cut at least (\d+)", problems(missed, base)).group(1))
    assert "2027-03-08" not in problems(missed, [*base, edit("p1", new_minutes=40 - cut)])


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        ([edit("h15", new_minutes=20)], "not a session in the upcoming plan"),
        ([edit("p1", new_date=date(2027, 3, 8))], "outside"),
        ([edit("p1"), edit("p2", "cancel")], "changes nothing"),
        ([edit("p2", "cancel"), edit("p2", "cancel")], "more than once"),
        ([edit("p3", new_date=date(2027, 3, 11))], "more than one session"),
        ([edit("p3", new_kind="tempo")], "back-to-back"),
    ],
)
def test_bad_edits_are_named(missed, edits, expected):
    assert expected in problems(missed, edits)


def test_no_rest_day(missed):
    # Tue 9 (done) to Mon 15 filled in.
    moves = [edit("p5", new_date=date(2027, 3, 12), new_kind="easy"), edit("p6", new_date=date(2027, 3, 15))]
    assert "no rest day" in problems(missed, moves)


def test_pain_blocks_hard_sessions(shin):
    assert "p2: tempo" in problems(shin, [], pain=True)


def test_race_and_taper_are_protected(shin):
    assert "only be changed by the athlete" in problems(shin, [edit("p9", "cancel")])
    assert "original taper" in problems(shin, [edit("p8", new_minutes=60)])
    assert "before the race" in problems(shin, [edit("p8", new_kind="tempo")])


def test_pain_backstop(missed, shin):
    assert mentions_pain(shin.note) and not mentions_pain(missed.note)


# The loop


@pytest.fixture
def agents(monkeypatch):
    """Stub the three agents; returns what the planner was told each time."""

    def install(proposals, reviews=(True,), pain=False):
        queue, verdicts, seen = list(proposals), list(reviews), []
        diagnosis = w.Diagnosis(
            what_happened="x", pain_reported=pain, evidence_session_ids=[], athlete_constraints=[], replan_goal="x"
        )
        monkeypatch.setattr(w, "assess", lambda s: diagnosis)

        def propose(s, d, pain, limits, rejected):
            seen.append(list(rejected))
            return w.Proposal(edits=queue.pop(0), message_to_athlete="Changed.")

        def review(s, plan, p):
            ok = verdicts.pop(0)
            return w.Review(approved=ok, problems=[] if ok else ["Friday is off limits"])

        monkeypatch.setattr(w, "propose", propose)
        monkeypatch.setattr(w, "review", review)
        return seen

    return install


def yes(plan, proposal):
    return w.fingerprint(plan)


def test_violations_go_back_to_the_planner(missed, agents, tmp_path):
    seen = agents([[], SAFE_MISSED])
    assert w.run(missed, yes, tmp_path).status == "published"
    assert "over the limit" in str(seen[1])
    assert (tmp_path / "plan.ics").read_text().count("BEGIN:VEVENT") == 9


def test_retry_limit_publishes_nothing(missed, agents, tmp_path):
    seen = agents([[]] * 10)
    result = w.run(missed, yes, tmp_path)
    assert (result.status, len(seen)) == ("no_safe_plan", w.MAX_ATTEMPTS)
    assert result.plan == missed.plan and not list(tmp_path.iterdir())


def test_reviewer_shares_the_retry_budget(missed, agents, tmp_path):
    seen = agents([[], SAFE_MISSED, SAFE_MISSED], reviews=[False, False])
    assert w.run(missed, yes, tmp_path).status == "no_safe_plan"
    assert "Friday" in str(seen[2]) and len(seen) == 3


@pytest.mark.parametrize("answer", [None, "fingerprint-of-another-plan"])
def test_nothing_is_published_without_approval_of_this_plan(missed, agents, tmp_path, answer):
    agents([SAFE_MISSED])
    result = w.run(missed, lambda plan, p: answer, tmp_path)
    assert result.status == "declined" and not list(tmp_path.iterdir())


def test_pain_rule_applies_even_if_the_model_misses_it(shin, agents, tmp_path):
    agents([[]] * 3, pain=False)
    assert "pain means no hard session" in str(w.run(shin, yes, tmp_path).trace)


def test_agent_failure_leaves_plan_unchanged(missed, agents, tmp_path):
    agents([])  # the planner call raises
    result = w.run(missed, yes, tmp_path)
    assert result.status == "error" and result.plan == missed.plan and not list(tmp_path.iterdir())
