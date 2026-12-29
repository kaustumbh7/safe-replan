"""Writes the approved plan as a calendar and a before/after page."""

from datetime import timedelta
from html import escape
from pathlib import Path

from rules import Scenario, Session

PAIN_NOTE = (
    "You mentioned pain. This plan only removes hard sessions for now; it does not clear you to race. "
    "If it persists or gets worse, see a physio or doctor before running on it."
)
CSS = """body{font:16px/1.5 system-ui;max-width:820px;margin:40px auto;padding:0 16px;color:#1d2521}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px;border-bottom:1px solid #dde3df}
.changed{background:#fff6d9}.warn{border-left:4px solid #b4472e;padding:8px 14px;background:#fbeeea}"""


def calendar(plan: list[Session], today: str) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//safe-replan//EN"]
    for x in plan:
        lines += [
            "BEGIN:VEVENT", f"UID:{x.id}@safe-replan.example", f"DTSTAMP:{today}T000000Z",
            f"DTSTART;VALUE=DATE:{x.date:%Y%m%d}", f"DTEND;VALUE=DATE:{x.date + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{x.kind.capitalize()} {x.minutes} min", "END:VEVENT",
        ]  # fmt: skip
    return "\r\n".join([*lines, "END:VCALENDAR", ""])


def page(s: Scenario, plan: list[Session], message: str, pain: bool) -> str:
    new = {x.id: x for x in plan}

    def cell(x: Session | None) -> str:
        return f"{x.date:%a %d %b}: {x.kind}, {x.minutes} min" if x else "Cancelled"

    rows = "".join(
        f'<tr class="{"" if new.get(x.id) == x else "changed"}"><td>{cell(x)}</td><td>{cell(new.get(x.id))}</td></tr>'
        for x in s.plan
    )
    warning = f'<p class="warn">{PAIN_NOTE}</p>' if pain else ""
    return (
        f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<title>{escape(s.name)}</title><style>{CSS}</style><h1>{escape(s.name)}</h1>"
        f"<p><b>Athlete wrote:</b> {escape(s.note)}</p><p><b>Reply:</b> {escape(message)}</p>{warning}"
        f"<table><tr><th>Before</th><th>After</th></tr>{rows}</table></html>\n"
    )


def publish(s: Scenario, plan: list[Session], message: str, pain: bool, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    ics, html = out / "plan.ics", out / "plan.html"
    ics.write_bytes(calendar(plan, f"{s.today:%Y%m%d}").encode())
    html.write_text(page(s, plan, message, pain))
    # Read back what was written instead of trusting that the write worked.
    written = ics.read_text()
    if any(f"UID:{x.id}@" not in written for x in plan) or written.count("BEGIN:VEVENT") != len(plan):
        raise RuntimeError("published calendar does not match the approved plan")
    return [ics.name, html.name]
