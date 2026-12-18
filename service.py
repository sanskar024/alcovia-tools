"""Domain rules for the synthetic Alcovia dataset."""
import json
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

from catalog import Refusal, invalid, validate
from faq import search

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf8"))


NOW = datetime.fromisoformat(load("meta")["now"])
IST = NOW.tzinfo
DENIED = "No access. Stop and use only the caller's authorised records."


def pick(row, keys):
    return {key: row[key] for key in keys.split()}


def index(rows, key):
    result = {}
    for row in rows:
        if result.setdefault(row[key], row) != row:
            raise ValueError("Conflicting records for a unique ID")
    return result


def scope():
    allowed = {}
    for sid, student in STUDENTS.items():
        allowed["teen", sid] = {sid}
    for role, filename in (("coach", "coaches"), ("parent", "parents")):
        for person in load(filename):
            uid = person[role + "_id"]
            allowed[role, uid] = {
                sid for sid in person["student_ids"] if sid in STUDENTS
                and (uid == STUDENTS[sid]["coach_id"] if role == "coach"
                     else uid in STUDENTS[sid]["parent_ids"])
            }
    return allowed


def clean_entry(row):
    entry = pick(row, "log_id student_id date text")
    entry["student_id"] = entry["student_id"].upper()
    if "/" in entry["date"]:
        entry["date"] = datetime.strptime(entry["date"], "%d/%m/%Y").date().isoformat()
    return entry


STUDENTS = index(load("students"), "student_id")
ACCESS = scope()
PLANS = index(load("roadmaps"), "student_id")
ENTRIES = sorted(map(clean_entry, load("progress_logs")), key=lambda e: e["date"])
FAQS = load("faqs")


def students(allowed, args):
    name = " ".join(args.get("name", "").casefold().split())
    results = []
    for sid in sorted(allowed):
        item = pick(STUDENTS[sid], "student_id name grade coach_id status")
        item["name"] = " ".join(item["name"].split())
        if name in item["name"].casefold():
            results.append(item)
    return {"students": results}


def roadmap(sid):
    plan = PLANS.get(sid)
    if not plan:
        raise Refusal("not_found", "No roadmap is recorded for this student.")
    # A newer explicit contradiction warrants review, not a guessed status.
    for entry in ENTRIES:
        if entry["student_id"] != sid or entry["date"] <= plan["updated_at"]:
            continue
        text = entry["text"].casefold()
        for goal in plan["goals"]:
            for m in goal["milestones"]:
                if (m["status"] == "done" and m["title"].casefold() in text
                        and "still pending" in text):
                    raise Refusal("needs_clarification",
                                  "Roadmap and progress disagree on " + m["title"] +
                                  ". Ask the coach to confirm.")
    result = pick(plan, "student_id updated_at")
    result["goals"] = [
        {**pick(goal, "goal_id title"),
         "milestones": [pick(m, "milestone_id title status due_date") for m in goal["milestones"]]}
        for goal in plan["goals"]
    ]
    return result


def progress(sid, args):
    for key in ("from", "to"):
        if key in args:
            try:
                if date.fromisoformat(args[key]).isoformat() != args[key]:
                    raise ValueError
            except ValueError:
                invalid("Use valid YYYY-MM-DD dates.")
    start, end = args.get("from", "0001-01-01"), args.get("to", "9999-12-31")
    if start > end:
        invalid("from must not be after to.")
    return {"entries": [e for e in ENTRIES if e["student_id"] == sid and start <= e["date"] <= end]}


def session_view(row):
    item = pick(row, "session_id student_id type mentor_name start duration_min status")
    item["summary"] = row["summary_for_family"] or None
    return item


def start(row):
    return datetime.fromisoformat(row["start"]).astimezone(IST)


def duration(row):
    return timedelta(minutes=row["duration_min"])


def in_break(day):
    return (day.month, day.day) >= (12, 30) or (day.month, day.day) <= (1, 3)


def proposed_time(value):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", value):
        invalid("Use an ISO timestamp with an explicit UTC offset or Z.")
    try:
        return datetime.fromisoformat(value).astimezone(IST)
    except (ValueError, OverflowError):
        invalid("Invalid date or time.")


class Service:
    def __init__(self, log=ROOT / "actions_log.jsonl"):
        self.lock = Lock()
        self.log = Path(log)
        self.log.touch(mode=0o600, exist_ok=True)
        self.restore()
        with self.log.open(encoding="utf8") as stream:
            for line in stream:
                self.apply(json.loads(line))

    def restore(self):
        self.sessions = index(load("sessions"), "session_id")
        self.moves = Counter()

    def reset(self):
        with self.lock:
            self.log.write_bytes(b"")
            self.restore()
            return {"ok": True, "data": {}}

    def apply(self, event):
        if event["tool"] == "reschedule_session":
            row = event["data"]["session"]
            self.sessions[row["session_id"]]["start"] = row["start"]
            self.moves[row["student_id"], event["at"][:7]] += 1

    def call(self, name, body):
        if not isinstance(body, dict) or body.keys() != {"caller_id", "role", "args"}:
            invalid("Expected caller_id, role and args.")
        caller, role = body["caller_id"], body["role"]
        if not isinstance(caller, str) or not isinstance(role, str):
            invalid("Identity fields must be strings.")
        allowed = ACCESS.get((role, caller))
        if allowed is None:
            raise Refusal("forbidden", DENIED)
        args = validate(name, body["args"])
        with self.lock:
            if name == "list_students":
                return students(allowed, args)
            if name == "search_faqs":
                return search(FAQS, role, args["query"])

            if name == "reschedule_session":
                row = self.sessions.get(args["session_id"])
                sid = row["student_id"] if row else None
            else:
                sid = args["student_id"]
            if sid not in allowed:
                raise Refusal("forbidden", DENIED)

            if name == "get_roadmap":
                return roadmap(sid)
            if name == "get_progress":
                return progress(sid, args)
            if name == "list_sessions":
                return self.list_sessions(sid, args.get("status"))

            if name == "reschedule_session":
                data = self.move(row, proposed_time(args["new_datetime"]))
            elif name == "escalate_to_coach":
                coach = STUDENTS[sid]["coach_id"]
                if sid not in ACCESS.get(("coach", coach), set()):
                    raise Refusal("not_found", "No verified coach assignment.")
                data = {"task": dict(task_id="T-" + uuid4().hex, student_id=sid,
                                     coach_id=coach, reason=args["reason"])}
            elif name == "log_feedback":
                data = {"feedback": dict(feedback_id="FB-" + uuid4().hex, student_id=sid)}
            else:
                invalid("Unsupported action.")

            event = dict(tool=name, at=NOW.isoformat(), role=role, caller_id=caller,
                         args=args, data=data)
            # Persist before publishing to readers. Replay restores the calendar on restart.
            with self.log.open("a", encoding="utf8") as stream:
                stream.write(json.dumps(event) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            self.apply(event)
            return data

    def list_sessions(self, sid, status):
        rows = [r for r in self.sessions.values() if r["student_id"] == sid]
        if status == "upcoming":
            rows = [r for r in rows if start(r) > NOW and r["status"] == "scheduled"]
        elif status == "past":
            rows = [r for r in rows if start(r) < NOW and r["status"] != "cancelled"]
        return {"sessions": [session_view(r) for r in sorted(rows, key=start)]}

    def move(self, row, target):
        sid = row["student_id"]
        if STUDENTS[sid]["status"] != "active":
            invalid("Programme is paused.")
        if row["status"] != "scheduled" or start(row) <= NOW:
            invalid("Only future scheduled bookings can move.")
        if min(start(row), target) < NOW + timedelta(hours=12):
            invalid("Allow at least 12 hours before both times.")
        if target == start(row):
            invalid("The session is already at that time.")
        if self.moves[sid, NOW.isoformat()[:7]] >= 3:
            invalid("Monthly reschedule limit reached.")
        if in_break(target) or in_break(target + duration(row) - timedelta(seconds=1)):
            invalid("Winter break runs from 30 Dec through 3 Jan IST.")
        for other in self.sessions.values():
            if other is row or other["status"] != "scheduled":
                continue
            if other["student_id"] != sid and other["mentor_id"] != row["mentor_id"]:
                continue
            if target < start(other) + duration(other) and start(other) < target + duration(row):
                invalid("Slot unavailable. Ask for another time.")
        return {"session": dict(session_view(row), start=target.isoformat())}
