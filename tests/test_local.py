import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import local  # noqa: E402
import job  # noqa: E402


class FakeOllama(BaseHTTPRequestHandler):
    replies = []      # what /api/chat answers, in order (dict, or (status, body))
    seen = []
    models = ["gemma4:12b-it-qat"]

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send(200, {"models": [{"name": n} for n in self.models]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.seen.append(body)
        r = FakeOllama.replies.pop(0) if FakeOllama.replies else {}
        if isinstance(r, tuple):
            self.send(r[0], r[1])
        else:
            self.send(200, {"message": {"content": r if isinstance(r, str) else json.dumps(r)}})

    def send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def plan_reply(**kw):
    return local.full(dict({"intent": "find"}, **kw))


class LocalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, "lockenv.cfg")
        with open(self.cfg, "w") as f:
            f.write("idle_minutes = 15\nagent_max_days = 90\nlocal_url = http://127.0.0.1:%d\n"
                    "local_timeout = 5\n" % self.srv.server_port)
        FakeOllama.replies, FakeOllama.seen = [], []

    def tearDown(self):
        self.tmp.cleanup()

    # ---- planning

    def test_list_everything_from_a_company(self):
        FakeOllama.replies = [plan_reply(sender="Hyatt Hotels", days=3650, want="list")]
        p = local.plan(self.cfg, "find all the emails from Hyatt")
        lk = p["find"]["lookups"]
        self.assertEqual(len(lk), 1)
        self.assertEqual((lk[0]["sender"], lk[0]["max"], lk[0]["days"]), ("hyatt", 25, 3650))
        self.assertEqual(p["question"], "")
        self.assertIn("fingeronit find --sender hyatt --days 3650 --max 25", p["command"])
        sent = FakeOllama.seen[0]
        self.assertEqual(sent["options"]["temperature"], 0)
        self.assertFalse(sent["think"])
        self.assertIn("format", sent)

    def test_a_fact_reads_and_also_tries_the_sender_alone(self):
        FakeOllama.replies = [plan_reply(sender="hyatt", words=["Global", "Rewards", "number", "my"],
                                         days=3650, want="read", question="What is my Hyatt number?")]
        p = local.plan(self.cfg, "find my Hyatt Global Rewards number")
        lk = p["find"]["lookups"]
        self.assertEqual(lk[0]["about"], ["global", "rewards"])  # filler dropped
        self.assertEqual(lk[1], {"sender": "hyatt", "about": [], "days": 3650, "want": "read", "max": 5})
        self.assertEqual(p["question"], "What is my Hyatt number?")
        checked = job.human_check(p["find"])
        self.assertTrue(checked["human"])
        self.assertEqual(checked["lookups"][0]["match"], "name")

    def test_domain_and_address_senders(self):
        FakeOllama.replies = [plan_reply(sender="@Amazon.com", words=["returns"])]
        self.assertEqual(local.plan(self.cfg, "x from amazon")["find"]["lookups"][0]["sender"], "amazon.com")
        FakeOllama.replies = [plan_reply(sender="Billing@Acme.com")]
        p = local.plan(self.cfg, "x from billing")
        self.assertEqual(job.human_check(p["find"])["lookups"][0]["match"], "address")

    def test_bad_plan_is_retried_once_then_explained(self):
        FakeOllama.replies = ["not json at all", plan_reply(sender="hyatt")]
        self.assertEqual(local.plan(self.cfg, "emails from hyatt")["intent"], "find")
        self.assertIn("did not work", FakeOllama.seen[1]["messages"][-1]["content"])
        FakeOllama.replies = [plan_reply(sender=""), plan_reply(sender="", words=["the"])]
        with self.assertRaises(local.NotUnderstood) as c:
            local.plan(self.cfg, "find stuff")
        self.assertIn("who sent it", str(c.exception))

    def test_cannot_send_or_delete(self):
        FakeOllama.replies = [local.full({"intent": "help"})]
        self.assertEqual(local.plan(self.cfg, "delete every email from Hyatt")["intent"], "help")
        FakeOllama.replies = [local.full({"intent": "send"}), local.full({"intent": "send"})]
        self.assertEqual(local.plan(self.cfg, "send mom a note")["intent"], "help")

    def test_writes_are_turned_down_before_any_model(self):
        for t in ("delete all the emails from Hyatt", "Please reply to Pat", "email my mom",
                  "Can you forward the receipt to Lee", "archive everything from Hyatt", "send it"):
            FakeOllama.seen = []
            self.assertEqual(local.plan(self.cfg, t)["intent"], "help", t)
            self.assertEqual(FakeOllama.seen, [], t)
        for t in ("emails from hyatt", "email from hyatt about points", "find the emails I sent to Pat",
                  "what did Hyatt send me", "show my archive of hyatt mail"):
            self.assertFalse(local.writes(t), t)

    def test_settings(self):
        FakeOllama.replies = [local.full({"intent": "config", "setting": "idle_minutes", "value": "10 minutes"})]
        p = local.plan(self.cfg, "close after 10 minutes idle")
        self.assertEqual((p["setting"], p["value"]), ("idle_minutes", "10"))
        local.setting_apply(self.cfg, p)
        with open(self.cfg) as f:
            self.assertIn("idle_minutes = 15\n", f.read())  # lockenv.cfg (in git) is left alone
        with open(job.local_of(self.cfg)) as f:
            self.assertIn("idle_minutes = 10\n", f.read())
        self.assertEqual(local.current(self.cfg, "idle_minutes"), "10")
        FakeOllama.replies = [local.full({"intent": "config", "setting": "agent_max_days", "value": "5000"})] * 2
        with self.assertRaises(local.NotUnderstood):
            local.plan(self.cfg, "let agents look back forever")
        FakeOllama.replies = [local.full({"intent": "config", "setting": "hey_version", "value": "9"})] * 2
        with self.assertRaises(local.NotUnderstood):
            local.plan(self.cfg, "use hey 9")
        for bad in ("~", "/", "~/.ssh"):
            with self.assertRaises(job.Refused):
                local.setting_value("agent_draft_folders", bad)

    # ---- failure states

    def test_ollama_not_running(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with open(self.cfg, "w") as f:
            f.write("local_url = http://127.0.0.1:%d\n" % port)
        with self.assertRaises(local.Unavailable) as c:
            local.plan(self.cfg, "emails from hyatt")
        self.assertIn("Ollama is not running", str(c.exception))
        with self.assertRaises(local.Unavailable):
            local.ping(self.cfg)

    def test_model_missing(self):
        FakeOllama.replies = [(404, {"error": "model 'gemma4:12b-it-qat' not found"})]
        with self.assertRaises(local.Unavailable) as c:
            local.plan(self.cfg, "emails from hyatt")
        self.assertIn("ollama pull gemma4:12b-it-qat", str(c.exception))
        FakeOllama.models = ["granite4.2:3b"]
        try:
            with self.assertRaises(local.Unavailable):
                local.ping(self.cfg)
        finally:
            FakeOllama.models = ["gemma4:12b-it-qat"]
        self.assertEqual(local.ping(self.cfg), "gemma4:12b-it-qat")

    def test_mail_never_leaves_the_mac(self):
        with open(self.cfg, "w") as f:
            f.write("local_url = https://api.example.com\n")
        with self.assertRaises(local.Unavailable) as c:
            local.plan(self.cfg, "emails from hyatt")
        self.assertIn("never leaves the machine", str(c.exception))

    # ---- extracting an answer

    def answer(self, text):
        return {"lookups": [{"threads": [{"id": "9", "date": "2026-01-02", "from": "hyatt@hyatt.com",
                                          "subject": "Welcome", "text": text}]}]}

    def test_answer_must_be_quoted_from_the_mail(self):
        text = "## From: World of Hyatt\n\nWelcome! Your member number is 512345678A. Enjoy."
        FakeOllama.replies = [{"found": True, "answer": "512345678A",
                               "quote": "Your member number is 512345678A."}]
        got, tried, dropped = local.extract(self.cfg, "What is my Hyatt member number?", self.answer(text))
        self.assertEqual(got["answer"], "512345678A")
        self.assertEqual(got["thread_id"], "9")

    def test_made_up_answers_are_thrown_away(self):
        text = "Welcome to World of Hyatt. Sign in to see your number."
        FakeOllama.replies = [{"found": True, "answer": "123456789",
                               "quote": "Your member number is 123456789."}]
        got, tried, dropped = local.extract(self.cfg, "What is my member number?", self.answer(text))
        self.assertIsNone(got)
        self.assertEqual((tried, dropped), (1, 1))

    def test_long_threads_are_read_in_small_parts_best_first(self):
        filler = "Nothing to see in this message. " * 200
        msgs = [filler, filler, "Your member number is 99887766.", filler]
        text = "\n\n---\n\n".join(msgs)
        FakeOllama.replies = [{"found": True, "answer": "99887766", "quote": "Your member number is 99887766."}]
        got, tried, _ = local.extract(self.cfg, "What is my member number?", self.answer(text))
        self.assertEqual(got["answer"], "99887766")
        self.assertEqual(tried, 1)  # the part with the number was read first
        for m in FakeOllama.seen:
            self.assertLess(len(m["messages"][1]["content"]), local.CHUNK + 400)


if __name__ == "__main__":
    unittest.main()
