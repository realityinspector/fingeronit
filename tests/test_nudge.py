import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import nudge  # noqa: E402

RID = "3f2a9c11aabbccdd"


def req(kind="ask", arrived=1000, wait=600):
    return {"id": RID, "kind": kind, "arrived": arrived, "wait": wait}


class NudgeTests(unittest.TestCase):
    def run_clock(self, r, cfg, seconds):
        n, out = nudge.Nudger(), []
        for t in range(r["arrived"], r["arrived"] + seconds):
            for m in n.tick(t, [r], cfg):
                out.append((t - r["arrived"], m))
        return out

    def test_arrival_repeat_and_last_call(self):
        cfg = dict(nudge.DEFAULTS)
        got = self.run_clock(req(wait=600), cfg, 600)
        self.assertEqual(got[0], (0, "ask 3f2a9c is waiting at your desk"))
        self.assertEqual([t for t, _ in got[1:-1]], [180, 360])  # every 3 minutes
        self.assertEqual(got[-1], (540, "ask 3f2a9c times out in 60 s"))
        self.assertIn("still waiting", got[1][1])

    def test_short_wait_gets_arrival_and_last_call(self):
        got = self.run_clock(req(wait=90), dict(nudge.DEFAULTS), 90)
        self.assertEqual([t for t, _ in got], [0, 30])
        # Too short to have a last call after the arrival nudge.
        got = self.run_clock(req(wait=60), dict(nudge.DEFAULTS), 60)
        self.assertEqual([t for t, _ in got], [0])

    def test_quiet_and_zero(self):
        cfg = dict(nudge.DEFAULTS, desk_nudge="off")
        self.assertEqual(self.run_clock(req(), cfg, 600), [])
        cfg = dict(nudge.DEFAULTS, desk_nudge_minutes=0, desk_nudge_final_seconds=0)
        self.assertEqual(len(self.run_clock(req(), cfg, 600)), 1)  # only the arrival

    def test_nothing_after_the_deadline_or_for_gone_requests(self):
        n = nudge.Nudger()
        self.assertEqual(n.tick(1700, [req(wait=600)], nudge.DEFAULTS), [])
        n.tick(1000, [req()], nudge.DEFAULTS)
        n.tick(1001, [], nudge.DEFAULTS)
        self.assertEqual(n.state, {})

    def test_words_carry_only_kind_and_short_id(self):
        for how in ("arrived", "again", "final"):
            text = nudge.words("draft", RID, how, 125)
            self.assertRegex(text, r"^draft 3f2a9c [a-z0-9 ()]+$")
            self.assertNotIn(RID, text)

    def test_settings(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "lockenv.cfg")
            self.assertEqual(nudge.settings(cfg), nudge.DEFAULTS)
            with open(cfg, "w") as f:
                f.write("desk_nudge = bell\ndesk_nudge_minutes = 5\ndesk_nudge_final_seconds = 30\n")
            self.assertEqual(nudge.settings(cfg), {"desk_nudge": "bell", "desk_nudge_minutes": 5,
                                                   "desk_nudge_final_seconds": 30})
            with open(os.path.join(d, "lockenv.local.cfg"), "w") as f:  # yours wins
                f.write("desk_nudge = quiet\ndesk_nudge_minutes = 9999\ndesk_nudge_final_seconds = x\n")
            got = nudge.settings(cfg)
            self.assertEqual(got["desk_nudge"], "off")
            self.assertEqual(got["desk_nudge_minutes"], nudge.MAX_MINUTES)
            self.assertEqual(got["desk_nudge_final_seconds"], 30)

    def test_queue_reads_kind_and_timing_only(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "in"))
            env = {"waiter": os.getpid(), "kind": "draft", "wait": 120,
                   "job": {"purpose": "SECRET-PURPOSE"}}
            with open(os.path.join(d, "in", RID + ".json"), "w") as f:
                json.dump(env, f)
            bad = {"waiter": os.getpid(), "kind": "send", "wait": 120, "job": {}}  # not a kind
            with open(os.path.join(d, "in", "aaaaaaaaaaaaaaaa.json"), "w") as f:
                json.dump(bad, f)
            gone = {"waiter": 99999998, "kind": "ask", "wait": 120, "job": {}}  # nobody waits
            with open(os.path.join(d, "in", "bbbbbbbbbbbbbbbb.json"), "w") as f:
                json.dump(gone, f)
            got = nudge.waiting(d)
            self.assertEqual([(r["id"], r["kind"], r["wait"]) for r in got], [(RID, "draft", 120)])
            self.assertNotIn("SECRET", json.dumps(got))

    def test_note_seen_done(self):
        with tempfile.TemporaryDirectory() as d:
            raw = json.dumps({"waiter": os.getpid(), "kind": "ask", "wait": 300,
                              "job": {"purpose": "SECRET-PURPOSE"}})
            nudge.note(d, RID, "1234567", raw)
            path = os.path.join(d, "open", RID + ".json")
            with open(path) as f:
                text = f.read()
            self.assertNotIn("SECRET", text)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(nudge.waiting(d)[0]["arrived"], 1234567)
            nudge.seen(d, RID)
            self.assertTrue(os.path.exists(os.path.join(d, "seen", RID)))
            nudge.done(d, RID)
            self.assertEqual(nudge.waiting(d), [])
            nudge.note(d, "../etc", "1", raw)  # not an id: ignored
            self.assertEqual(os.listdir(os.path.join(d, "open")), [])

    def test_ring_uses_the_given_command_and_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            stub = os.path.join(d, "stub")
            with open(stub, "w") as f:
                f.write('#!/bin/sh\nprintf "%s" "$1" > "%s/out"\n' % ("%s", d))
            os.chmod(stub, 0o700)
            os.environ["FINGERONIT_NUDGE_CMD"] = stub
            try:
                nudge.ring.mode = "notify"
                nudge.ring("ask 3f2a9c is waiting at your desk")
                with open(os.path.join(d, "out")) as f:
                    self.assertEqual(f.read(), "ask 3f2a9c is waiting at your desk")
                os.environ["FINGERONIT_NUDGE_CMD"] = os.path.join(d, "missing")
                nudge.ring("x")  # a broken notifier must not stop the desk
                nudge.ring.mode = "both"
                nudge.ring("x")
            finally:
                del os.environ["FINGERONIT_NUDGE_CMD"]
                nudge.ring.mode = "both"


if __name__ == "__main__":
    unittest.main()
