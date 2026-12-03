"""The private-participant filter: messages only among your private
participants never reach an agent. Written before lib/private.py."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import attach  # noqa: E402
import job  # noqa: E402
import private  # noqa: E402
import thread  # noqa: E402

ME = "me.myself@example.com"
PARTNER = "fopartnertest@gmail.com"
FRIEND = "friend@example.com"
NOW = datetime.now(timezone.utc)


def when(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


NAMES = {ME: "Sam Owner", PARTNER: "Pat Partner", FRIEND: "Riley Friend"}


def person(a, name=None):
    if name is None:
        name = NAMES.get(a, a.split("@")[0].title())
    return {"name": name, "email_address": a}


def msg(i, who, to=(), cc=(), bcc=(), body=None, days=1, subject=None, atts=None):
    e = {"id": i, "kind": "message", "created_at": when(days), "creator": person(who),
         "recipients": {"to": [person(a) for a in to], "cc": [person(a) for a in cc],
                        "bcc": [person(a) for a in bcc]},
         "body": body if body is not None else "BODY-%s says hello.\nA second line for message %s." % (i, i)}
    if subject is not None:
        e["subject"] = subject
    if atts is not None:
        e["attachments"] = atts
    return e


def doc(*entries):
    return json.dumps({"ok": True, "data": list(entries)})


class Cfg:
    """A lockenv.cfg in a temp folder."""

    def __init__(self, text=""):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "lockenv.cfg")
        with open(self.path, "w") as f:
            f.write(text)

    def load(self):
        return private.load(self.path)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def mixed_thread(m3_body=None):
    """Sam -> Riley cc Pat; Pat -> Sam only; Riley -> Sam and Pat."""
    return [
        msg(1, ME, to=[FRIEND], cc=[PARTNER], days=5, subject="Dinner plans",
            body="Riley, are you free Friday for dinner with us?\nPat is coming too."),
        msg(2, PARTNER, to=[ME], days=4, subject="Re: Dinner plans",
            body="PRIVATE-TEXT just between us.\nPRIVATE-SECOND line of the private message."),
        msg(3, FRIEND, to=[ME, PARTNER], days=3, subject="Re: Dinner plans",
            body=m3_body or "Friday works for me.\nSee you both there."),
    ]


class Harness:
    """Runs one lookup the way the desk does: candidates from pick, a thread
    read for each (lazily, until max + 1 are kept), judge, rows, answer."""

    def __init__(self, cfg, threads, lookups, chars=20000, clean=True):
        self.cfg, self.threads = cfg, threads
        self.work = tempfile.mkdtemp()
        self.job = {"purpose": "Find the dinner details for the calendar", "lookups": lookups,
                    "chars": chars, "clean": clean}
        with open(os.path.join(self.work, "job.json"), "w") as f:
            json.dump(self.job, f)

    def run(self, cands_by_lookup):
        for i, cands in enumerate(cands_by_lookup):
            judged = []
            for tid in cands:
                if sum(1 for x in judged if x.startswith("K\t")) > self.job["lookups"][i]["max"]:
                    break
                cand = "%s\t%s\t%s\t%s" % (tid, "2026-01-01 00:00", "search-row@example.com", "SEARCH-ROW-SUBJECT")
                raw = os.path.join(self.work, "j_%s.json" % tid)
                with open(raw, "w") as f:
                    f.write(doc(*self.threads[tid]))
                md = os.path.join(self.work, "t%d_%s.md" % (i, tid))
                judged.append(private.judge_line(self.job, i, raw, md, self.cfg, cand))
            rows = private.rows(self.job, i, judged)
            with open(os.path.join(self.work, "l%d.tsv" % i), "w") as f:
                f.write("".join(r + "\n" for r in rows))
            with open(os.path.join(self.work, "j%d.txt" % i), "w") as f:
                f.write("".join(x + "\n" for x in judged))
        lim = dict(job.DEFAULTS)
        return job.answer(self.job, self.work, lim)

    def note(self):
        return private.note(self.job, self.work)

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)


def lookup(address=FRIEND, d="from", want="read", mx=3, days=30, about=()):
    return {"dir": d, "address": address, "about": list(about), "days": days, "max": mx,
            "want": want, "keep": "newest", "match": "address"}


class Normalize(unittest.TestCase):
    def test_case_and_display_names(self):
        self.assertEqual(private.norm_addr('"Pat" <FoPartnerTest@Gmail.com>'), PARTNER)
        self.assertEqual(private.norm_addr("<Me.Myself@EXAMPLE.com>"), ME)
        self.assertEqual(private.norm_addr("  me.myself@example.com "), ME)

    def test_gmail_dots_and_tags(self):
        self.assertEqual(private.norm_addr("fo.partner.test+x@gmail.com"), PARTNER)
        self.assertEqual(private.norm_addr("Fo.Partner.Test+news@googlemail.com"), PARTNER)

    def test_dots_kept_elsewhere(self):
        self.assertEqual(private.norm_addr("me.myself+x@example.com"), "me.myself+x@example.com")
        self.assertNotEqual(private.norm_addr("memyself@example.com"), ME)

    def test_unparseable(self):
        for bad in ("", None, "Pat", "no at sign", "a@b", "<>", 42, "x@@y.com"):
            self.assertIsNone(private.norm_addr(bad), bad)


class Config(unittest.TestCase):
    def test_nothing_set_withholds_everything(self):
        for text in ("kind = fingeronit-lockenv\n", "private_participants =\n"):
            c = Cfg(text)
            try:
                p = c.load()
                self.assertTrue(p.missing)
                self.assertTrue(private.is_private(msg(1, FRIEND, to=[ME]), p))
                self.assertIn("bad\t", "\n".join(private.doctor_lines(p)))
                self.assertEqual(private.main(["ready", c.path]), 1)
            finally:
                c.close()

    def test_a_named_set_alone_is_enough(self):
        c = Cfg("private_set.family = a@x.example, b@y.example\n")
        try:
            p = c.load()
            self.assertFalse(p.missing)
            self.assertFalse(private.is_private(msg(1, FRIEND, to=[ME]), p))
            self.assertEqual(private.main(["ready", c.path]), 0)
        finally:
            c.close()

    def test_configured_line_and_extra_sets(self):
        c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER)
                + "private_set.family = a@x.example, b@y.example\n")
        try:
            p = c.load()
            self.assertFalse(p.missing)
            self.assertEqual(p.warnings, [])
            self.assertTrue(private.is_private(msg(1, PARTNER, to=[ME]), p))
            self.assertTrue(private.is_private(msg(1, "a@x.example", to=["b@y.example"]), p))
            # Each set stands alone: a message across two sets is not private.
            self.assertFalse(private.is_private(msg(1, "a@x.example", to=[ME]), p))
            text = "\n".join(private.doctor_lines(p))
            self.assertIn(ME, text)
            self.assertIn(PARTNER, text)
            self.assertIn("family", text)
        finally:
            c.close()

    def test_local_cfg_line_wins(self):
        c = Cfg("private_participants = a@x.example, b@y.example\n")
        try:
            with open(os.path.join(c.dir, "lockenv.local.cfg"), "w") as f:
                f.write("private_participants = c@z.example, d@z.example\n")
            p = c.load()
            self.assertTrue(private.is_private(msg(1, "c@z.example", to=["d@z.example"]), p))
            self.assertFalse(private.is_private(msg(1, "a@x.example", to=["b@y.example"]), p))
        finally:
            c.close()

    def test_bad_address_is_a_warning(self):
        c = Cfg("private_participants = %s, not-an-address\n" % ME)
        try:
            p = c.load()
            self.assertTrue(any("not-an-address" in w for w in p.warnings))
        finally:
            c.close()


class Messages(unittest.TestCase):
    def setUp(self):
        self.c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER))
        self.p = self.c.load()

    def tearDown(self):
        self.c.close()

    def test_bcc_third_party_is_not_private(self):
        # Pat -> Sam, Bcc a third party, as Sam's sent copy shows it.
        self.assertFalse(private.is_private(msg(1, PARTNER, to=[ME], bcc=[FRIEND]), self.p))

    def test_variants_match(self):
        e = msg(1, PARTNER, to=[ME])
        e["creator"] = {"name": "Pat", "email_address": '"Pat" <FoPartnerTest@Gmail.com>'}
        self.assertTrue(private.is_private(e, self.p))
        e["creator"] = {"name": "", "email_address": "fo.partner.test+x@gmail.com"}
        self.assertTrue(private.is_private(e, self.p))
        e["recipients"]["to"] = [{"name": "S", "email_address": "ME.MYSELF@example.com"}]
        self.assertTrue(private.is_private(e, self.p))

    def test_missing_headers_withheld(self):
        e = msg(1, FRIEND, to=[ME])
        del e["recipients"]
        self.assertTrue(private.is_private(e, self.p))
        e = msg(1, FRIEND, to=[ME])
        e["creator"] = {"name": "Riley", "email_address": ""}
        self.assertTrue(private.is_private(e, self.p))
        e = msg(1, FRIEND, to=[])
        self.assertTrue(private.is_private(e, self.p))  # no recipient at all
        e = msg(1, FRIEND, to=["garbage"])
        self.assertTrue(private.is_private(e, self.p))
        e = msg(1, FRIEND, to=[ME])
        del e["creator"]
        self.assertTrue(private.is_private(e, self.p))

    def test_render_drops_private_messages(self):
        text = thread.render(doc(*mixed_thread()), clean=True, priv=self.p)
        self.assertIn("Friday works for me", text)
        self.assertIn("free Friday for dinner", text)
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn(when(4), text)
        self.assertNotIn("(#2)", text)
        full = thread.render(doc(*mixed_thread()), clean=False, priv=self.p)
        self.assertNotIn("PRIVATE", full)
        self.assertNotIn(when(4), full)


QUOTE_PRIVATE = ("Sounds lovely, count me in.\n\n"
                 "On Tue, Apr 14, 2026 at 9:30 AM Pat Partner <fo.partner.test@gmail.com> wrote:\n"
                 "> PRIVATE-TEXT just between us.\n> PRIVATE-SECOND line of the private message.")
QUOTE_NAME_ONLY = ("Sounds lovely, count me in.\n\nOn Tue, Apr 14, 2026, Pat wrote:\n"
                   "> PRIVATE-QUOTED words that appear nowhere else.\n> PRIVATE-QUOTED more of them here.")
QUOTE_ME_KEPT = ("Friday works for me.\n\nOn Mon, Apr 13, 2026 at 9:30 AM Sam Owner <me.myself@example.com> wrote:\n"
                   "> Riley, are you free Friday for dinner with us?\n> Pat is coming too.")
FORWARD_PRIVATE = ("Riley, see below.\n\n---------- Forwarded message ---------\n"
                   "From: Pat Partner <fo.partner.test@gmail.com>\nDate: Tue, Apr 14, 2026\n"
                   "Subject: just us\nTo: Sam <me.myself@example.com>\n\n"
                   "PRIVATE-FORWARD text of a private message.\nPRIVATE-FORWARD second line.")
TOP_POSTED_PRIVATE = ("Count me in.\n\n-----Original Message-----\nFrom: Pat Partner <fo.partner.test@gmail.com>\n"
                      "Sent: Tuesday\nTo: Sam Owner <me.myself@example.com>\nSubject: us\n\n"
                      "PRIVATE-OUTLOOK body line one.\nPRIVATE-OUTLOOK body line two.")


class Quotes(unittest.TestCase):
    def setUp(self):
        self.c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER))
        self.p = self.c.load()

    def tearDown(self):
        self.c.close()

    def entries(self, body):
        return mixed_thread(m3_body=body)

    def test_quote_of_private_removed_in_clean_mode(self):
        for body in (QUOTE_PRIVATE, QUOTE_NAME_ONLY, FORWARD_PRIVATE, TOP_POSTED_PRIVATE):
            text = thread.render(doc(*self.entries(body)), clean=True, priv=self.p)
            self.assertNotIn("PRIVATE", text, body[:40])
            self.assertIn(body.split("\n")[0], text)

    def test_quote_of_private_withholds_message_in_full_mode(self):
        for body in (QUOTE_PRIVATE, QUOTE_NAME_ONLY, FORWARD_PRIVATE, TOP_POSTED_PRIVATE):
            kept, held = private.screen(self.entries(body), self.p, clean=False)
            self.assertEqual([e["id"] for e in kept], [1], body[:40])
            self.assertEqual(len(held), 2)
            text = thread.render(doc(*self.entries(body)), clean=False, priv=self.p)
            self.assertNotIn("PRIVATE", text)
            self.assertNotIn(body.split("\n")[0], text)

    def test_quote_of_a_kept_message_stays(self):
        # Riley quotes Sam's message to him: not private, kept even in --full.
        kept, held = private.screen(self.entries(QUOTE_ME_KEPT), self.p, clean=False)
        self.assertEqual([e["id"] for e in kept], [1, 3])
        full = thread.render(doc(*self.entries(QUOTE_ME_KEPT)), clean=False, priv=self.p)
        self.assertIn("> Riley, are you free Friday", full)

    def test_bare_quote_of_private_text_removed(self):
        body = "Agreed.\n\n> PRIVATE-TEXT just between us.\n> PRIVATE-SECOND line of the private message.\n\nRiley"
        text = thread.render(doc(*self.entries(body)), clean=True, priv=self.p)
        self.assertNotIn("PRIVATE", text)
        self.assertIn("Agreed.", text)
        self.assertIn("Riley", text)


class Lookups(unittest.TestCase):
    def setUp(self):
        self.c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER))
        self.p = self.c.load()
        self.h = None

    def tearDown(self):
        self.c.close()
        if self.h:
            self.h.close()

    def run_one(self, threads, cands, lk=None, chars=20000, clean=True):
        self.h = Harness(self.p, threads, [lk or lookup()], chars=chars, clean=clean)
        return self.h.run([cands])

    def test_pair_only_thread_fully_withheld(self):
        threads = {"700": [msg(1, PARTNER, to=[ME], subject="SECRET-SUBJECT", days=2)]}
        ans = self.run_one(threads, ["700"], lookup(address=PARTNER))
        lk = ans["lookups"][0]
        self.assertEqual(lk["threads"], [])
        self.assertEqual(lk["withheld_private"], 1)
        self.assertFalse(lk["more_matched"])
        blob = json.dumps(ans)
        for leak in ("700", "SECRET-SUBJECT", "SEARCH-ROW-SUBJECT", "BODY-1", when(2)[:10]):
            self.assertNotIn(leak, blob)

    def test_mixed_thread_keeps_messages_one_and_three(self):
        ans = self.run_one({"800": mixed_thread()}, ["800"])
        lk = ans["lookups"][0]
        self.assertEqual(lk["withheld_private"], 1)
        t = lk["threads"][0]
        self.assertEqual(t["id"], "800")
        self.assertIn("free Friday for dinner", t["text"])
        self.assertIn("Friday works for me", t["text"])
        self.assertNotIn("PRIVATE", json.dumps(ans))
        self.assertNotIn(when(4), json.dumps(ans))
        # The row comes from kept messages, never from the search row.
        self.assertEqual(t["from"], FRIEND)
        self.assertEqual(t["subject"], "Re: Dinner plans")
        self.assertNotEqual(t["date"], "2026-01-01 00:00")

    def test_newest_private_message_does_not_date_the_thread(self):
        threads = {"801": [msg(1, FRIEND, to=[ME, PARTNER], days=5, subject="Plan"),
                           msg(2, ME, to=[PARTNER], days=1, subject="Re: Plan, just us")]}
        ans = self.run_one(threads, ["801"])
        t = ans["lookups"][0]["threads"][0]
        self.assertNotIn("just us", json.dumps(ans))
        expect = (NOW - timedelta(days=5)).astimezone().strftime("%Y-%m-%d")
        self.assertTrue(t["date"].startswith(expect), t["date"])

    def test_subject_only_from_kept_messages(self):
        threads = {"802": [msg(1, PARTNER, to=[ME], days=5, subject="SECRET-FIRST"),
                           msg(2, FRIEND, to=[ME], days=4)]}  # the kept one carries no subject
        ans = self.run_one(threads, ["802"])
        self.assertNotIn("SECRET-FIRST", json.dumps(ans))
        self.assertNotIn("SEARCH-ROW-SUBJECT", json.dumps(ans))

    def test_unchanged_when_nothing_is_private(self):
        threads = {"803": [msg(1, FRIEND, to=[ME], days=2)]}
        ans = self.run_one(threads, ["803"])
        t = ans["lookups"][0]["threads"][0]
        self.assertEqual(ans["lookups"][0]["withheld_private"], 0)
        self.assertEqual((t["date"], t["from"], t["subject"]),
                         ("2026-01-01 00:00", "search-row@example.com", "SEARCH-ROW-SUBJECT"))

    def test_more_matched_does_not_count_private_threads(self):
        threads = {"901": [msg(1, FRIEND, to=[ME])],
                   "902": [msg(1, PARTNER, to=[ME])],
                   "903": [msg(1, ME, to=[PARTNER])]}
        ans = self.run_one(threads, ["901", "902", "903"], lookup(mx=1))
        lk = ans["lookups"][0]
        self.assertEqual([t["id"] for t in lk["threads"]], ["901"])
        self.assertFalse(lk["more_matched"])
        threads["904"] = [msg(1, FRIEND, to=[ME])]
        self.h.close()
        ans = self.run_one(threads, ["901", "902", "904"], lookup(mx=1))
        self.assertTrue(ans["lookups"][0]["more_matched"])

    def test_thread_that_matched_only_by_private_messages_is_dropped(self):
        # A from-Riley lookup: Riley's only message is private-free, but outside the window.
        threads = {"810": [msg(1, FRIEND, to=[ME, PARTNER], days=60),
                           msg(2, PARTNER, to=[ME], days=1)]}
        ans = self.run_one(threads, ["810"], lookup(days=30))
        self.assertEqual(ans["lookups"][0]["threads"], [])

    def test_budget_split_is_the_same_with_private_messages(self):
        long_body = "\n".join("Line %d of a long ordinary message about the plan." % k for k in range(400))
        plain = {"A": [msg(1, FRIEND, to=[ME], body=long_body, days=2)],
                 "B": [msg(1, FRIEND, to=[ME], body=long_body.replace("plan", "trip"), days=3)]}
        with_private = {"A": plain["A"] + [msg(2, PARTNER, to=[ME], body="PRIVATE " * 3000, days=1)],
                        "B": plain["B"],
                        "C": [msg(1, ME, to=[PARTNER], body="PRIVATE " * 3000, days=1)]}
        a = self.run_one(plain, ["A", "B"], chars=4000)
        self.h.close()
        b = self.run_one(with_private, ["C", "A", "B"], chars=4000)
        ta = {t["id"]: t for t in a["lookups"][0]["threads"]}
        tb = {t["id"]: t for t in b["lookups"][0]["threads"]}
        self.assertEqual(sorted(tb), ["A", "B"])
        for k in ("A", "B"):
            self.assertEqual(ta[k]["text"], tb[k]["text"])
            self.assertEqual(ta[k]["text_length"], tb[k]["text_length"])

    def test_note_is_for_the_human_only(self):
        self.run_one({"800": mixed_thread()}, ["800"])
        note = self.h.note()
        self.assertIn(PARTNER, note)
        self.assertIn("Re: Dinner plans", note)
        self.assertIn("1", note)


class Refusals(unittest.TestCase):
    LK = {"from": FRIEND, "about": ["dinner"], "days": 30}

    def test_ask_json_cannot_turn_the_filter_off(self):
        lim = dict(job.DEFAULTS)
        base = {"purpose": "Find the dinner details for the calendar", "lookups": [dict(self.LK)]}
        for field, value in (("private", False), ("respect_private", False), ("private_filter", "off"),
                             ("private_participants", []), ("unfiltered", True)):
            req = dict(base)
            req[field] = value
            with self.assertRaises(job.Refused):
                job.check(req, lim)
            req = dict(base, lookups=[dict(self.LK, **{field: value})])
            with self.assertRaises(job.Refused):
                job.check(req, lim)

    def test_attachments_cannot_turn_the_filter_off(self):
        with self.assertRaises(job.Refused):
            attach.check({"purpose": "Read the attached lease for the move", "thread": "111", "private": False})

    def test_private_thread_refused_like_an_unknown_id(self):
        d = tempfile.mkdtemp()
        try:
            shown = os.path.join(d, "desk-shown")
            with open(shown, "w") as f:
                f.write("%d 700\n" % int(NOW.timestamp()))
            req = {"purpose": "Read the attached lease for the move", "thread": "999"}
            with self.assertRaises(job.Refused) as unknown:
                attach.stage(req, shown)
            self.assertEqual(str(unknown.exception), attach.not_shown("999"))
            # 700 was shown (by an older fingeronit) but holds only private messages.
            c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER))
            try:
                t = os.path.join(d, "t.json")
                with open(t, "w") as f:
                    f.write(doc(msg(1, PARTNER, to=[ME], atts=[{"filename": "us.jpg"}])))
                ids, held = private.attachment_ids(t, json.dumps({"data": [{"id": "1.a", "filename": "us.jpg"}]}), c.load())
                self.assertIsNone(ids)
            finally:
                c.close()
            self.assertEqual(attach.not_shown("700").replace("700", "999"), attach.not_shown("999"))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Attachments(unittest.TestCase):
    def setUp(self):
        self.c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER))
        self.p = self.c.load()
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        self.c.close()
        shutil.rmtree(self.d, ignore_errors=True)

    def ids(self, entries, listing):
        t = os.path.join(self.d, "t.json")
        with open(t, "w") as f:
            f.write(doc(*entries))
        return private.attachment_ids(t, json.dumps({"ok": True, "data": listing}), self.p)

    def test_only_kept_messages_attachments(self):
        entries = [msg("m1", FRIEND, to=[ME, PARTNER], atts=[{"filename": "menu.pdf"}]),
                   msg("m2", PARTNER, to=[ME], atts=[{"filename": "us.jpg"}])]
        ids, held = self.ids(entries, [{"id": "m1.a1", "filename": "menu.pdf"},
                                       {"id": "m2.a1", "filename": "us.jpg"}])
        self.assertEqual(ids, ["m1.a1"])
        self.assertEqual(held, 1)

    def test_unmappable_attachment_in_mixed_thread_withheld(self):
        entries = [msg(1, FRIEND, to=[ME, PARTNER], atts=[{"filename": "menu.pdf"}]),
                   msg(2, PARTNER, to=[ME], atts=[{"filename": "menu.pdf"}])]
        ids, held = self.ids(entries, [{"id": "zz", "filename": "menu.pdf"},
                                       {"id": "yy", "filename": "other.bin"}])
        self.assertEqual(ids, [])
        self.assertEqual(held, 2)

    def test_filename_maps_when_unique_to_kept(self):
        entries = [msg(1, FRIEND, to=[ME, PARTNER], atts=[{"filename": "menu.pdf"}]),
                   msg(2, PARTNER, to=[ME], atts=[{"filename": "us.jpg"}])]
        ids, held = self.ids(entries, [{"id": "zz", "filename": "menu.pdf"},
                                       {"id": "yy", "filename": "us.jpg"}])
        self.assertEqual(ids, ["zz"])

    def test_no_private_messages_keeps_everything(self):
        entries = [msg(1, FRIEND, to=[ME])]
        ids, held = self.ids(entries, [{"id": "a", "filename": "x"}, {"id": "b", "filename": "y"}])
        self.assertEqual((ids, held), (["a", "b"], 0))


class SentCheck(unittest.TestCase):
    def test_strip_keeps_the_shape(self):
        c = Cfg("private_participants = %s, %s\n" % (ME, PARTNER))
        try:
            out = json.loads(private.strip_doc(doc(*mixed_thread()), c.load()))
            self.assertEqual([e["id"] for e in out["data"]], [1, 3])
            self.assertNotIn("PRIVATE", json.dumps(out))
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
