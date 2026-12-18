"""One source of truth for discovery and argument validation."""
import re


class Refusal(Exception):
    def __init__(self, code, message):
        self.error = {"code": code, "message": message}


def invalid(message):
    raise Refusal("invalid_request", message)


def string(description, **rules):
    return dict(type="string", description=description, minLength=1, pattern=r"\S", **rules)


STUDENT = string("Exact student_id returned by list_students. Never infer it from a name.")
DAY = string("Inclusive calendar date, YYYY-MM-DD.", format="date")
TOOLS = {}


def register(name, description, required, /, **fields):
    schema = dict(type="object", properties=fields, required=required.split(),
                  additionalProperties=False)
    TOOLS[name] = dict(name=name, description=description, parameters=schema)


register("list_students",
         "Resolve a name within the caller's students. Ask which student if several match. "
         "Never choose the first by default.", "",
         name=string("Optional case-insensitive part of a name. Omit to list all in scope."))
register("get_roadmap",
         "Read goals, milestones and due dates. A missing plan is not a completed plan. "
         "If records conflict, ask the coach to confirm.", "student_id", student_id=STUDENT)
register("list_sessions",
         "Look up session IDs, times and family summaries. Use upcoming for future bookings "
         "and past for history. Omit status to include cancellations.", "student_id",
         student_id=STUDENT, status=string("Time filter", enum=["past", "upcoming"]))
register("get_progress",
         "Read chronological progress notes. Omit either date for an open end. "
         "An empty list means no entries in that range.", "student_id",
         **{"student_id": STUDENT, "from": DAY, "to": DAY})
register("search_faqs",
         "Find current programme policy by topic. If results are empty, do not guess. "
         "Use student tools for personal records.", "query",
         query=string("One specific policy question or topic, e.g. refund window."))
register("reschedule_session",
         "Move a confirmed upcoming booking once the user specifies the session and exact time. "
         "Check list_sessions first. On conflict ask for another slot.", "session_id new_datetime",
         session_id=string("Exact session_id from list_sessions."),
         new_datetime=string("ISO 8601 timestamp including offset or Z. Use +05:30 for IST.",
                             format="date-time"))
register("escalate_to_coach",
         "Create a task for the assigned coach when human help is needed. "
         "Do not promise a message was sent.", "student_id reason summary",
         student_id=STUDENT, reason=string("Short topic, e.g. mentor_change."),
         summary=string("Describe the issue and requested next step without unrelated details."))
register("log_feedback",
         "Record a comment or complaint once. For follow-up use escalate_to_coach.",
         "student_id text", student_id=STUDENT, text=string("The caller's actual feedback."))


def validate(name, args):
    if name not in TOOLS:
        raise Refusal("not_found", "Unknown tool. See GET /tools.")
    schema = TOOLS[name]["parameters"]
    fields = schema["properties"]
    if not isinstance(args, dict) or args.keys() - fields.keys():
        invalid("Supply an args object with only the documented fields.")
    for key in schema["required"]:
        if key not in args:
            raise Refusal("needs_clarification", f"Ask the caller for {key}.")
    for key, value in args.items():
        if not isinstance(value, str) or not re.search(fields[key]["pattern"], value):
            invalid(f"Provide a nonblank string for {key}.")
        if "enum" in fields[key] and value not in fields[key]["enum"]:
            invalid(f"Unsupported {key}.")
    return {k: v.strip() for k, v in args.items()}
