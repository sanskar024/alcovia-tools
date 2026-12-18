"""Small curated vocabulary for the supplied English FAQ collection."""
import re

# General words alone should never turn an unrelated question into policy.
GENERIC = set("""a an the is my we i our how what do does are can please tell me about
of on at if for in when where to it be get have there and with you who your this
student parent session mentor coach programme alcovia app policy help time
data long often change support hour offer available will happen that currently kind method""".split())

ALIASES = {
    "reschedule": "move moving postpone rescheduling rescheduled shift rebook",
    "refund": "reimbursement refundable",
    "programme": "program",
    "miss": "missed missing misses absent",
    "pause": "paused pausing freeze",
    "contact": "reach message contacting",
    "payment": "pay paying upi instalment installment card banking",
    "sibling": "brother sister",
    "retention": "renewal renew",
    "protected": "privacy secure protection security",
    "escalation": "escalate escalated",
    "download": "install",
    "tracked": "track tracking",
    "change": "switch replace changing",
    "roadmap": "milestone goal",
    "certificate": "certification",
    "break": "holiday vacation",
    "workshop": "webinar",
    "report": "reports reporting",
    "university": "college admissions admission",
}
WORDS = {word: root for root, group in ALIASES.items() for word in group.split()}


def terms(text):
    result = set()
    for word in re.findall("[a-z0-9]+", text.casefold()):
        if word not in GENERIC and word not in WORDS and len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        result.add(WORDS.get(word, word))
    return result


def topics(words):
    tags = words - GENERIC
    for pair in ("mentor change", "session long", "mentor long", "progress often",
                 "support hour", "student data", "session change"):
        if set(pair.split()) <= words:
            tags.add(pair)
    if "duration" in words or "length" in words:
        tags.add("session long")
    if "session change" in tags and "mentor change" not in tags:
        tags.add("reschedule")
    if not tags and words & {"programme", "alcovia"}:
        tags.add("overview")
    if "notice" in words:
        tags.add("reschedule")
    if "progress often" in tags:
        tags.add("report")
    if "data" in words:
        tags.add("protected")
    if "whatsapp" in words:
        tags.add("support hour")
    return tags


def search(rows, role, query):
    latest = {}
    for row in rows:
        question = row["question"].casefold().strip()
        if row["updated_at"] > latest.get(question, {}).get("updated_at", ""):
            latest[question] = row

    words = terms(query)
    wanted = topics(words)
    ranked = []
    for question, row in latest.items():
        if row["audience"] != "all" and not (role == "coach" and row["audience"] == "internal"):
            continue
        candidate = terms(question)
        shared = topics(candidate) & wanted
        if "retention" in wanted and "retention" not in candidate:
            continue
        if "sibling" in wanted and "sibling" not in candidate:
            continue
        exact = words == candidate
        if not (exact or shared):
            continue
        score = (exact, len(shared), len(words & candidate))
        ranked.append((score, row))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return {"results": [{k: row[k] for k in ("faq_id", "question", "answer", "updated_at")}
                        for _, row in ranked[:3]]}
