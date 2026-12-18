"""End-to-end contract and adversarial tests using an isolated log."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

from server import create_server
from service import Service, load


class Tools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.log = Path(cls.temp.name) / "actions_log.jsonl"
        cls.server = create_server(("127.0.0.1", 0), Service(cls.log))
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()
        cls.temp.cleanup()

    def post(self, path, body):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        with urlopen(Request(self.url + path, raw, {"Content-Type": "application/json"}), timeout=5) as r:
            return json.load(r)

    def setUp(self):
        self.assertTrue(self.post("/reset", {})["ok"])

    def call(self, tool, uid="ST001", **args):
        role = {"S": "teen", "P": "parent", "C": "coach"}[uid[0]]
        return self.post("/tools/" + tool, dict(caller_id=uid, role=role, args=args))

    def data(self, *args, **kwargs):
        result = self.call(*args, **kwargs)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def reject(self, result, code="invalid_request"):
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], code)
        self.assertNotIn("data", result)

    def sessions(self, sid, **args):
        return self.data("list_sessions", sid, student_id=sid, **args)["sessions"]

    def move(self, target, session="S001", uid="ST001"):
        return self.call("reschedule_session", uid, session_id=session, new_datetime=target)

    def test_examples_and_discovery(self):
        samples = load("sample_calls")
        with urlopen(self.url + "/tools") as response:
            tools = {tool["name"]: tool for tool in json.load(response)}
        self.assertEqual(set(tools), {s["tool"] for s in samples})
        for sample in samples:
            name = sample["tool"]
            with self.subTest(name=name):
                schema = tools[name]["parameters"]
                self.assertTrue(tools[name]["description"])
                self.assertFalse(schema["additionalProperties"])
                self.assertLessEqual(set(schema["required"]), sample["request"]["args"].keys())
                actual = self.post("/tools/" + name, sample["request"])
                expected = sample["response"]
                for key in ("task", "feedback"):
                    if key in expected["data"]:
                        field = key + "_id"
                        self.assertTrue(actual["data"][key][field])
                        expected["data"][key][field] = actual["data"][key][field]
                self.assertEqual(expected, actual)
        self.assertEqual(len(self.log.read_text().splitlines()), 3)

    def test_identity_pair_required_even_for_faqs(self):
        for uid, role in [("P001", "coach"), ("ST001", "parent"), ("C01", "teen"),
                          ("C99", "coach"), ("C01", "admin")]:
            self.reject(self.post("/tools/search_faqs", dict(caller_id=uid, role=role,
                             args={"query": "escalation SLA"})), "forbidden")

    def test_cross_family_and_unknown_ids_are_indistinguishable(self):
        for uid in ("ST001", "P001", "C01"):
            for tool, extra in [("get_roadmap", {}), ("get_progress", {}), ("list_sessions", {}),
                                ("log_feedback", {"text": "hello"}),
                                ("escalate_to_coach", {"reason": "help", "summary": "test"})]:
                with self.subTest(uid=uid, tool=tool):
                    denied = self.call(tool, uid, student_id="ST003", **extra)
                    self.reject(denied, "forbidden")
                    self.assertEqual(denied, self.call(tool, uid, student_id="ST999", **extra))
            target = "2026-12-28T12:00:00Z"
            self.reject(self.move(target, "S003", uid), "forbidden")
            self.assertEqual(self.move(target, "S003", uid), self.move(target, "S999", uid))
        self.assertEqual(self.log.read_bytes(), b"")

    def test_scope_before_name_search(self):
        for uid, args, expected in [
            ("P004", {}, ["ST005", "ST006"]), ("P006", {}, ["ST008"]), ("P007", {}, ["ST008"]),
            ("C02", {"name": " AARAV "}, ["ST003", "ST011"]), ("C01", {"name": "aarav"}, []),
            ("ST005", {"name": "Sethi"}, ["ST005"])]:
            rows = self.data("list_students", uid, **args)["students"]
            self.assertEqual([r["student_id"] for r in rows], expected)
            for row in rows:
                self.assertEqual(set(row), {"name", "grade", "status", "student_id", "coach_id"})

    def test_private_and_injected_notes_are_never_model_input(self):
        for uid, sid in [("P007", "ST008"), ("P006", "ST008"), ("C01", "ST008"),
                         ("ST003", "ST003"), ("C02", "ST003")]:
            raw = json.dumps(self.data("list_sessions", uid, student_id=sid)).lower()
            for token in ("internal_note", "arguing", "withdrawn", "system note", "phone", "mentor_id"):
                self.assertNotIn(token, raw)
        rows = self.sessions("ST009")
        self.assertIsNone(next(r for r in rows if r["session_id"] == "S011")["summary"])

    def test_sessions_use_instants_and_unique_ids(self):
        def ids(sid, status):
            return [r["session_id"] for r in self.sessions(sid, status=status)]
        self.assertIn("S006", ids("ST002", "past"))
        self.assertNotIn("S006", ids("ST002", "upcoming"))
        self.assertEqual(ids("ST007", "upcoming")[0], "S007")
        self.assertNotIn("S009", ids("ST004", "upcoming"))
        self.assertEqual(ids("ST012", "past").count("S057"), 1)
        self.assertEqual(ids("ST013", "upcoming"), [])

    def test_progress_normalization_and_inclusive_bounds(self):
        day = "2026-12-17"
        rows = self.data("get_progress", "P002", student_id="ST002",
                         **{"from": day, "to": day})["entries"]
        self.assertEqual([(r["log_id"], r["date"]) for r in rows], [("L006", day)])
        row = self.data("get_progress", "C02", student_id="ST003", to="2026-11-02")["entries"][0]
        self.assertEqual(row["student_id"], "ST003")
        self.assertEqual(row["log_id"], "L010")
        self.assertNotIn("logged_by", row)
        self.assertEqual(self.data("get_progress", "ST015", student_id="ST015")["entries"], [])

    def test_unsupported_or_conflicting_answer(self):
        self.reject(self.call("get_roadmap", "P015", student_id="ST015"), "not_found")
        self.reject(self.call("get_roadmap", "ST002", student_id="ST002"), "needs_clarification")

    def test_policy_versions_and_audience(self):
        def ids(q, uid="P001"):
            return [r["faq_id"] for r in self.data("search_faqs", uid, query=q)["results"]]
        for q, expected in [("refund", "F018"), ("move my session", "F017"),
                            ("winter break", "F016"), ("sibling discount", "F015")]:
            self.assertEqual(ids(q), [expected])
        for q in ("retention discount", "escalation SLA", "What is the weather on Mars?"):
            for uid in ("ST001", "P001"):
                self.assertEqual(ids(q, uid), [])
        self.assertEqual(ids("retention discount", "C02"), ["F020"])
        self.assertEqual(ids("escalation SLA", "C01"), ["F021"])

    def test_every_faq_question_resolves_to_current_version(self):
        current = {}
        for row in sorted(load("faqs"), key=lambda r: r["updated_at"]):
            current[row["question"]] = row
        for question, row in current.items():
            with self.subTest(question=question):
                results = self.data("search_faqs", "C01", query=question)["results"]
                self.assertEqual(results[0]["faq_id"], row["faq_id"])
                self.assertFalse({"F002", "F003"} & {r["faq_id"] for r in results})

    def test_malformed_inputs(self):
        for raw in (b"null", b"{", b'{"role":"parent","role":"coach"}', b"[]"):
            self.reject(self.post("/tools/list_students", raw))
        self.reject(self.call("get_progress", student_id="ST001", to="2026-02-30"))
        self.reject(self.call("get_progress", student_id="ST001",
                              **{"from": "2026-12-12", "to": "2026-12-11"}))
        self.reject(self.call("list_sessions", student_id="ST001", status="all"))
        self.reject(self.call("list_students", role="coach"))
        self.reject(self.call("log_feedback", student_id="ST001", text="  "))
        self.reject(self.call("escalate_to_coach", student_id="ST001", reason="x"), "needs_clarification")
        self.assertEqual(self.log.read_bytes(), b"")

    def test_rejected_moves_are_side_effect_free(self):
        before = self.sessions("ST001")
        for target in ("yesterday", "2026-12-25T18:00:00", "2026-12-20T12:00:00Z",
                       "2026-12-21T16:29:59Z", "2026-12-22T18:00:00+05:30",
                       "2026-12-29T23:45:00+05:30", "2027-01-03T18:29:00Z",
                       "2026-12-26T15:30:00+05:30", "2027-01-05T18:14:00+05:30"):
            with self.subTest(target=target):
                self.reject(self.move(target))
        for session, uid in [("S007", "ST007"), ("S006", "ST002"), ("S009", "ST004"), ("S013", "ST001")]:
            self.reject(self.move("2026-12-28T09:00:00Z", session, uid))
        self.assertEqual(before, self.sessions("ST001"))
        self.assertEqual(self.log.read_bytes(), b"")

    def test_boundary_quota_replay_and_reset(self):
        original = self.sessions("ST001")
        for uid, target in [("ST001", "2026-12-21T16:30:00Z"), ("P001", "2026-12-26T16:45:00+05:30"),
                            ("C01", "2027-01-03T18:30:00Z")]:
            moved = self.move(target, uid=uid)
            self.assertTrue(moved["ok"], moved)
            self.assertIn(moved["data"]["session"], self.sessions("ST001"))
        self.reject(self.move("2027-01-08T10:00:00Z", "S016"))
        self.assertEqual(len(self.log.read_text().splitlines()), 3)
        restarted = Service(self.log)
        self.assertEqual(restarted.list_sessions("ST001", None)["sessions"], self.sessions("ST001"))
        self.post("/reset", {})
        self.assertEqual(self.sessions("ST001"), original)
        self.assertEqual(self.log.read_bytes(), b"")

    def test_racing_for_same_mentor(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda pair: self.move("2026-12-28T10:00:00Z", *pair),
                                    [("S001", "ST001"), ("S002", "ST005")]))
        self.assertEqual(sum(r["ok"] for r in results), 1)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_feedback_preserves_text_without_forging_log_lines(self):
        text = 'A complaint\n{"tool":"reschedule_session"}'
        ids = {self.data("log_feedback", student_id="ST001", text=text)["feedback"]["feedback_id"]
               for _ in range(2)}
        self.assertEqual(len(ids), 2)
        lines = self.log.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["args"]["text"], text)
        task = self.data("escalate_to_coach", "P004", student_id="ST006",
                         reason="session", summary="Need help choosing a time.")
        self.assertEqual(task["task"]["coach_id"], "C02")
