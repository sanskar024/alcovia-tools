# Alcovia assistant tools

Run **`python server.py`** from this directory with Python 3.11+ (standard library only).
The service listens on **http://127.0.0.1:8000**. Override `HOST` or `PORT` if needed.
Run **`python -m unittest -v`** separately. Tests launch an isolated HTTP server and use a temporary log.

```sh
curl localhost:8000/tools
curl -H 'Content-Type: application/json' localhost:8000/tools/list_students \
  -d '{"caller_id":"P004","role":"parent","args":{}}'
curl -X POST localhost:8000/reset
```

## Access and answers

- The [brief](https://github.com/gaurav-alcovia/sde-intern-take-home/blob/main/ASSIGNMENT.md) assumes authenticated identities. The service checks role and ID together, then requires self-access or matching links on both records. Unknown and out-of-scope IDs return the same denial. P004 has two children, ST008 has two parents, and C02 knows two Aaravs. Name search returns all authorised matches. Actions require exact IDs.
- Only family summaries reach the model, even for coaches. S010 contains an injected instruction and S012 contains sensitive family details. Missing summaries stay null. Only coaches can retrieve internal FAQs. English keyword matching keeps the latest version of each question and returns an empty list for no match.
- The clock comes from `meta.json`. Compare instants across offsets, count S006 as past despite its label, and collapse identical S057 rows. Show S068 as recorded even though it falls during the break. Exclude cancellations from filtered lists.
- Normalise L006’s day-first date and L010’s lowercase ID. L057 disputes a completed ST002 milestone, so request clarification on that roadmap. This check recognises explicit “still pending” evidence only. ST015 has no plan (`not_found`) or progress (empty list).

## Actions and limits

All scoped roles can act. Only active students’ future scheduled bookings can move. F017 supersedes F002. Require 12 hours before both slots and allow three successful moves per student per IST request month. Assume no earlier moves. Block the 30 Dec–3 Jan break (F016) and overlapping student or mentor intervals. Adjacent slots are allowed. No separate availability feed exists.

One process serialises checks and writes. Successful actions append to private `actions_log.jsonl` and replay on restart. Reset clears it. Nothing is sent externally. Keep this demo local. A deployed version needs upstream identity verification, restricted reset access and protected log storage.
