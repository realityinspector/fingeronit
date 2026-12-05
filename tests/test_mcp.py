"""bin/fingeronit-mcp: an MCP (stdio) front for the four agent commands, and
nothing else. A stub stands in for bin/fingeronit and records each call."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "bin", "fingeronit-mcp")

STUB = r'''#!/bin/bash
log="$(dirname "$0")/calls.jsonl"
input="$(cat)"
/usr/bin/python3 -c 'import json,sys; print(json.dumps({"argv": sys.argv[1], "stdin": sys.stdin.read()}))' "$*" <<< "$input" >> "$log"
code="$(cat "$(dirname "$0")/exit" 2>/dev/null || printf 0)"
if [[ " $* " == *" --check "* ]]; then
  printf 'Allowed. Your human would read:\n'
else
  printf '{"ok": %s, "echo": %s}\n' "$([[ "$code" == 0 ]] && printf true || printf false)" "$input"
fi
exit "$code"
'''


class Server:
    def __init__(self, d):
        env = dict(os.environ, FINGERONIT_MCP_BIN=os.path.join(d, "fingeronit"))
        self.p = subprocess.Popen([SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env, text=True, bufsize=1)
        self.n = 0

    def rpc(self, method, params=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()
        while True:
            m = json.loads(self.p.stdout.readline())
            if m.get("id") == self.n:
                return m

    def notify(self, method):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.p.stdin.flush()

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)
        self.p.stdout.close()
        self.p.stderr.close()


class Mcp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="fo-mcp-")
        stub = os.path.join(self.d, "fingeronit")
        with open(stub, "w") as f:
            f.write(STUB)
        os.chmod(stub, 0o700)
        self.s = Server(self.d)

    def tearDown(self):
        self.s.close()

    def calls(self):
        with open(os.path.join(self.d, "calls.jsonl")) as f:
            return [json.loads(l) for l in f]

    def exit_with(self, code):
        with open(os.path.join(self.d, "exit"), "w") as f:
            f.write(str(code))

    def call(self, name, args):
        return self.s.rpc("tools/call", {"name": name, "arguments": args})

    def test_handshake_and_tools(self):
        r = self.s.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "t", "version": "0"}})["result"]
        self.assertEqual(r["protocolVersion"], "2025-06-18")
        self.assertIn("tools", r["capabilities"])
        self.s.notify("notifications/initialized")
        self.assertEqual(self.s.rpc("ping")["result"], {})
        tools = self.s.rpc("tools/list")["result"]["tools"]
        self.assertEqual(sorted(t["name"] for t in tools), ["ask", "attachments", "draft", "sent"])
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertFalse(t["inputSchema"]["additionalProperties"])

    def test_unknown_protocol_gets_ours(self):
        r = self.s.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual(r["protocolVersion"], "2025-06-18")

    def test_ask_runs_the_cli_json_form(self):
        req = {"purpose": "Find the alpha note News sent me last week",
               "lookups": [{"from": "news@example.com", "about": ["alpha"], "days": 30}]}
        r = self.call("ask", dict(req, wait_seconds=42))["result"]
        self.assertFalse(r["isError"])
        self.assertTrue(r["content"][0]["text"].startswith("exit 0 (done)"))
        self.assertEqual(r["structuredContent"]["echo"], req)
        self.assertEqual(r["structuredContent"]["exit_code"], 0)
        c = self.calls()[-1]
        self.assertEqual(c["argv"], "ask --json --wait 42")
        self.assertEqual(json.loads(c["stdin"]), req)

    def test_check_never_waits_or_asks(self):
        r = self.call("draft", {"purpose": "p", "to": ["pat@example.com"], "body": "hi", "check": True})["result"]
        self.assertIn("Your human would read", r["content"][0]["text"])
        self.assertEqual(self.calls()[-1]["argv"], "draft --json --check")
        self.assertNotIn("check", json.loads(self.calls()[-1]["stdin"]))

    def test_each_tool_maps_to_its_own_command_only(self):
        for name, args in (("attachments", {"purpose": "p", "thread": "7"}), ("sent", {"draft_id": "777"})):
            self.call(name, args)
            self.assertEqual(self.calls()[-1]["argv"].split()[0], name)

    def test_exit_codes_are_errors_with_their_meaning(self):
        for code, word in ((2, "refused"), (3, "said no"), (75, "no desk is open"), (124, "timed out")):
            self.exit_with(code)
            r = self.call("sent", {"draft_id": "777"})["result"]
            self.assertTrue(r["isError"])
            self.assertIn("exit %d" % code, r["content"][0]["text"])
            self.assertIn(word, r["content"][0]["text"])

    def test_no_other_command_is_reachable(self):
        for name in ("find", "nl", "export", "desk", "doctor", "../bin/fingeronit", "ask; find"):
            r = self.call(name, {})
            self.assertIn("error", r, name)
        self.assertFalse(os.path.exists(os.path.join(self.d, "calls.jsonl")))
        self.assertIn("error", self.s.rpc("resources/list"))

    def test_bad_wait_is_refused_before_running(self):
        for w in (0, -1, 99999, "600", True):
            r = self.call("sent", {"draft_id": "777", "wait_seconds": w})["result"]
            self.assertTrue(r["isError"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "calls.jsonl")))

    def test_closing_stdin_still_answers_a_waiting_call(self):
        slow = os.path.join(self.d, "fingeronit")
        with open(slow) as f:
            body = f.read()
        with open(slow, "w") as f:
            f.write(body.replace('input="$(cat)"', 'input="$(cat)"; sleep 7'))
        self.s.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                         "params": {"name": "sent", "arguments": {"draft_id": "777"}}}) + "\n")
        self.s.p.stdin.close()
        m = json.loads(self.s.p.stdout.readline())
        self.assertEqual(m["id"], 9)
        self.assertFalse(m["result"]["isError"])
        self.s.p.wait(timeout=10)
        self.s.p.stdin = open(os.devnull, "w")

    def test_bad_json_line_does_not_kill_the_server(self):
        self.s.p.stdin.write("not json\n")
        self.s.p.stdin.flush()
        self.assertEqual(json.loads(self.s.p.stdout.readline())["error"]["code"], -32700)
        self.assertEqual(self.s.rpc("ping")["result"], {})


if __name__ == "__main__":
    unittest.main()
