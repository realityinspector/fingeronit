import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import draft  # noqa: E402
from job import Refused  # noqa: E402


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.realpath(self.tmp.name)
        self.ok = os.path.join(self.dir, "deliverables")
        os.mkdir(self.ok)
        self.deck = self.put("deck.pdf", b"deck-bytes")
        self.lim = dict(draft.DEFAULTS, folders=[self.ok], agent_draft_max_mb=1)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data, where=None):
        p = os.path.join(where or self.ok, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def req(self, **kw):
        r = {"purpose": "Send Acme the signed deck we discussed", "to": ["pat@acme.example"],
             "subject": "The deck", "body": "Hi Pat,\n\nHere it is.\n", "attach": [self.deck]}
        r.update(kw)
        return r

    def refused(self, r, words, lim=None):
        with self.assertRaises(Refused) as c:
            draft.check(r, lim or self.lim)
        self.assertIn(words, str(c.exception))

    def test_good(self):
        j = draft.check(self.req(), self.lim)
        self.assertEqual(j["attach"][0]["name"], "deck.pdf")
        self.assertEqual(j["body"], "Hi Pat,\n\nHere it is.\n")

    def test_no_send_no_bcc(self):
        self.refused(self.req(send=True), "unknown field")
        self.refused(self.req(bcc=["x@y.example"]), "unknown field")
        for flag in ("--send", "--bcc"):
            with self.assertRaises(Refused):
                draft.from_args(["--purpose", "x" * 20, flag, "a@b.example"])

    def test_addresses(self):
        for bad in ("acme.example", "*@acme.example", "Pat <pat@acme.example>"):
            self.refused(self.req(to=[bad]), "full email addresses")
        self.refused(self.req(to=[]), "--to is required")
        self.refused(self.req(cc=["pat@acme.example"]), "listed twice")
        many = ["p%d@acme.example" % i for i in range(11)]
        self.refused(self.req(to=many), "10 recipients at most")

    def test_body_and_subject(self):
        self.refused(self.req(body=" \n"), "missing")
        self.refused(self.req(body="x" * 20001), "too long")
        self.refused(self.req(body="bell\x07"), "plain text")
        self.refused(self.req(subject=None), "--subject")
        self.refused(self.req(reply_to_thread="12"), "keeps the thread's subject")

    def test_attachment_places(self):
        self.refused(self.req(attach=["/etc/hosts"]), "never attached")
        self.refused(self.req(attach=[self.put("x.txt", b"x", self.dir)]), "outside the folders")
        self.refused(self.req(attach=[self.put(".env", b"k")]), "hidden")
        self.refused(self.req(attach=[self.put("a/.git/config", b"k")]), "hidden")
        link = os.path.join(self.ok, "link.pdf")
        os.symlink(self.deck, link)
        self.refused(self.req(attach=[link]), "symlink")
        self.refused(self.req(attach=["deck.pdf"]), "full paths")
        self.refused(self.req(attach=[self.deck, self.deck]), "twice")
        self.refused(self.req(attach=[self.deck]), "attachments are off", dict(self.lim, folders=[]))
        home = dict(self.lim, folders=[os.path.expanduser("~")])
        self.refused(self.req(attach=[self.deck]), "attachments are off", home)

    def test_size_names_the_file_that_tipped_it(self):
        big = self.put("video.mp4", b"v" * (1024 * 1024))
        self.refused(self.req(attach=[self.deck, big]), "video.mp4 takes the attachments over 1 MB")

    def test_stage_copies_and_hashes(self):
        with tempfile.TemporaryDirectory() as stagedir:
            j = draft.stage(self.req(), self.lim, "/nonexistent", "/nonexistent", stagedir)
            a = j["attach"][0]
            with open(a["staged"], "rb") as f:
                self.assertEqual(f.read(), b"deck-bytes")
            # Changing the original afterwards does not change what is attached.
            self.put("deck.pdf", b"swapped")
            with open(a["staged"], "rb") as f:
                self.assertEqual(f.read(), b"deck-bytes")
            self.assertEqual(len(a["sha256"]), 64)
            args = draft.provider_args(j)
            self.assertEqual(args[:2], ["compose", "--draft"])
            self.assertIn("--attach=" + a["staged"], args)
            self.assertNotIn("send", " ".join(args[:2]))

    def test_reply_thread_must_have_been_shown(self):
        shown = os.path.join(self.dir, "shown")
        now = int(time.time())
        with open(shown, "w") as f:
            f.write("%d 111\n%d 222\n" % (now, now - 40 * 86400))
        r = self.req(reply_to_thread="111", subject=None)
        with tempfile.TemporaryDirectory() as s:
            j = draft.stage(r, self.lim, shown, "/nonexistent", s, now)
        self.assertEqual(draft.provider_args(j)[:4], ["reply", "111", "--draft", "--replace-recipients"])
        for tid in ("222", "333"):
            with tempfile.TemporaryDirectory() as s, self.assertRaises(Refused) as c:
                draft.stage(self.req(reply_to_thread=tid, subject=None), self.lim, shown, "/x", s, now)
            self.assertIn("never sent to you", str(c.exception))

    def test_hourly_limit(self):
        drafts = os.path.join(self.dir, "drafts")
        now = int(time.time())
        with open(drafts, "w") as f:
            f.write("".join("%d r%d\n" % (now - 60, i) for i in range(5)))
        with tempfile.TemporaryDirectory() as s, self.assertRaises(Refused) as c:
            draft.stage(self.req(), self.lim, "/x", drafts, s, now)
        self.assertIn("limit is 5 an hour", str(c.exception))

    def test_result_has_no_content(self):
        with tempfile.TemporaryDirectory() as s:
            j = draft.stage(self.req(), self.lim, "/x", "/x", s)
            out = draft.result(j, json.dumps({"ok": True, "data": {"id": 777}}))
        self.assertEqual(out["draft_id"], "777")
        self.assertNotIn("Here it is", json.dumps(out))
        with self.assertRaises(Refused):
            draft.result(j, "not json")

    def test_describe_shows_everything(self):
        with tempfile.TemporaryDirectory() as s:
            j = draft.stage(self.req(body="line\n" * 3000), self.lim, "/x", "/x", s)
        text = draft.describe(j)
        self.assertEqual(text.count("line\n"), 3000)
        self.assertIn("sha256 " + j["attach"][0]["sha256"][:12], text)
        self.assertIn(self.deck, text)
        self.assertTrue(text.endswith("This creates a draft. It does not send."))

    def test_config(self):
        cfg = os.path.join(self.dir, "cfg")
        with open(cfg, "w") as f:
            f.write("agent_draft_max_mb = 900\nagent_drafts_per_hour = 2\nagent_draft_folders = %s:~/x\n" % self.ok)
        lim = draft.limits_from(cfg)
        self.assertEqual(lim["agent_draft_max_mb"], 25)
        self.assertEqual(lim["agent_drafts_per_hour"], 2)
        self.assertEqual(lim["folders"][0], self.ok)


if __name__ == "__main__":
    unittest.main()
