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
        self.home = draft.HOME
        draft.HOME = self.dir  # the temp folder plays the human's home

    def tearDown(self):
        draft.HOME = self.home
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
        self.refused(self.req(attach=["/bin/ls"]), "outside your human's home folder")
        self.refused(self.req(attach=[self.put(".env", b"k")]), "hidden")
        self.refused(self.req(attach=[self.put("a/.git/config", b"k")]), "hidden")
        link = os.path.join(self.ok, "link.pdf")
        os.symlink(self.deck, link)
        self.refused(self.req(attach=[link]), "symlink")
        self.refused(self.req(attach=["deck.pdf"]), "full paths")
        self.refused(self.req(attach=[self.deck, self.deck]), "twice")
        self.refused(self.req(attach=[self.put("a/.git/config", b"k", self.dir)]), "hidden")

    def test_outside_the_folders_is_asked_not_refused(self):
        card = self.put("card.png", b"c", os.path.join(self.dir, "work", "cards"))
        for lim in (self.lim, dict(self.lim, folders=[]), dict(self.lim, folders=[self.dir])):
            j = draft.check(self.req(attach=[self.deck, card]), lim)
            self.assertEqual(draft.outside(j), [os.path.dirname(card)] if lim["folders"] == [self.ok]
                             else [self.ok, os.path.dirname(card)])
        self.assertIn("Not in a folder you have allowed", draft.describe(j))
        self.assertEqual(draft.outside(draft.check(self.req(), self.lim)), [])

    def test_allow_for_good(self):
        cfg = self.put("lockenv.cfg", b"agent_max_days = 90\nagent_draft_folders = %s\n" % self.ok.encode(), self.dir)
        cards = os.path.join(self.dir, "work", "cards")
        draft.allow(cfg, [cards])
        draft.allow(cfg, [cards])
        self.assertEqual(draft.limits_from(cfg)["folders"], [self.ok, cards])
        with open(cfg) as f:
            self.assertNotIn(cards, f.read())  # lockenv.cfg is in git: your folders stay out of it
        local = os.path.join(self.dir, "lockenv.local.cfg")
        with open(local) as f:
            self.assertEqual(f.read().count(cards), 1)
        self.assertEqual(os.stat(local).st_mode & 0o777, 0o600)
        for bad in (self.dir, "/", "/etc"):
            with self.assertRaises(Refused):
                draft.allow(cfg, [bad])

    def test_size_names_the_file_that_tipped_it(self):
        big = self.put("video.mp4", b"v" * (1024 * 1024))
        self.refused(self.req(attach=[self.deck, big]), "video.mp4 takes the attachments over the mail service's 1 MB limit")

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

    def saved(self, **kw):
        with tempfile.TemporaryDirectory() as s:
            j = draft.stage(self.req(**kw), self.lim, "/x", "/x", s)
        return j

    def test_body_edited_is_a_yes_or_no_and_a_hash_of_what_was_asked(self):
        import hashlib
        ok = json.dumps({"ok": True, "data": {"id": 777}})
        j = self.saved()
        out = draft.result(j, ok)
        self.assertIs(out["body_edited"], False)
        self.assertEqual(out["body_requested_sha256"], hashlib.sha256(b"Hi Pat,\n\nHere it is.\n").hexdigest())
        edited = draft.check_text("Hi Pat,\n\nHere it is. P.S. call me.\n", "the body", 1,
                                  self.lim["agent_draft_max_body"], lines=True)
        j2 = dict(j, body=edited)
        out2 = draft.result(j2, ok)
        self.assertIs(out2["body_edited"], True)
        self.assertEqual(out2["body_requested_sha256"], out["body_requested_sha256"])
        # Nothing about what the human typed comes back: no text, no hash of it.
        text = json.dumps(out2)
        self.assertNotIn("P.S.", text)
        self.assertNotIn(hashlib.sha256(edited.encode()).hexdigest(), text)
        # Edited and then put back is not an edit.
        self.assertIs(draft.result(dict(j2, body=j["body"]), ok)["body_edited"], False)

    def test_body_edited_ignores_line_ending_style(self):
        j = self.saved(body="one\r\ntwo\r\n")
        self.assertIs(draft.result(j, json.dumps({"ok": True, "data": {"id": 1}}))["body_edited"], False)

    def test_an_agent_cannot_send_the_hash_fields(self):
        self.refused(self.req(body_requested_sha256="0" * 64), "unknown field")
        self.refused(self.req(body_edited=False), "unknown field")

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
        lim = draft.limits_from(cfg, "gmail")
        self.assertEqual(lim["agent_draft_max_mb"], 25)  # Gmail's own limit; config only lowers it
        self.assertEqual(draft.limits_from(cfg, "hey")["agent_draft_max_mb"], 900)
        self.assertIsNone(draft.limits_from("/nonexistent", "hey")["agent_draft_max_mb"])
        self.assertEqual(draft.limits_from("/nonexistent", "gmail")["agent_draft_max_mb"], 25)
        self.assertEqual(lim["agent_drafts_per_hour"], 2)
        self.assertEqual(lim["folders"][0], self.ok)


if __name__ == "__main__":
    unittest.main()
