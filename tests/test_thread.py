import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import thread  # noqa: E402


def entry(i, who, body, to=(), cc=(), bcc=()):
    c = lambda a: {"name": a.split("@")[0].title(), "email_address": a}  # noqa: E731
    return {"id": i, "kind": "message", "created_at": "2026-04-1%dT09:30" % i, "creator": c(who),
            "recipients": {"to": [c(a) for a in to], "cc": [c(a) for a in cc], "bcc": [c(a) for a in bcc]},
            "body": body}


FIRST = "Hi Sam,\n\nThe lease is ready to sign on Monday.\nPlease bring two forms of ID.\n\nPat"
REPLY = ("Great, Monday works.\n\nOn Sun, Apr 12, 2026 at 9:30 AM Pat <pat@x.example> wrote:\n"
         "> Hi Sam,\n>\n> The lease is ready to sign on Monday.\n> Please bring two forms of ID.\n>\n> Pat")
REPLY2 = ("See you both.\n\n-----Original Message-----\nFrom: Sam\nSent: Monday\nTo: Pat\n\n"
          "Great, Monday works.\n\nOn Sun, Apr 12, 2026 at 9:30 AM Pat <pat@x.example> wrote:\n"
          "> The lease is ready to sign on Monday.\n> Please bring two forms of ID.")


class ThreadTests(unittest.TestCase):
    def doc(self, *entries):
        return json.dumps({"ok": True, "data": list(entries)})

    def test_headers_show_to_cc_bcc(self):
        out = thread.render(self.doc(entry(1, "pat@x.example", "hi", ["sam@x.example"],
                                           ["lee@x.example"], ["boss@x.example"])))
        self.assertIn("## From: Pat <pat@x.example> — 2026-04-11T09:30 (#1)", out)
        self.assertIn("To: Sam <sam@x.example>", out)
        self.assertIn("Cc: Lee <lee@x.example>", out)
        self.assertIn("Bcc: Boss <boss@x.example>", out)

    def test_full_mode_keeps_everything(self):
        out = thread.render(self.doc(entry(1, "pat@x.example", FIRST), entry(2, "sam@x.example", REPLY)))
        self.assertEqual(out.count("The lease is ready"), 2)

    def test_clean_drops_repeated_history(self):
        out = thread.render(self.doc(entry(1, "pat@x.example", FIRST), entry(2, "sam@x.example", REPLY),
                                     entry(3, "lee@x.example", REPLY2)), clean=True)
        self.assertEqual(out.count("The lease is ready"), 1)
        self.assertEqual(out.count("Great, Monday works."), 1)
        self.assertIn("See you both.", out)
        self.assertEqual(out.count("[quoted earlier message removed]"), 2)

    def test_clean_keeps_a_quote_of_mail_not_in_the_thread(self):
        out = thread.render(self.doc(entry(1, "sam@x.example", REPLY)), clean=True)
        self.assertIn("> The lease is ready to sign on Monday.", out)

    def test_interleaved_short_quotes_stay(self):
        body = "> Monday?\nYes, Monday.\n> Two forms of ID?\nPassport and licence."
        out = thread.render(self.doc(entry(1, "pat@x.example", "Monday?\nTwo forms of ID?"),
                                     entry(2, "sam@x.example", body)), clean=True)
        self.assertIn("> Monday?", out)
        self.assertIn("Passport and licence.", out)

    def test_strips_what_bleach_strips(self):
        dirty = ('<html><head><style>p{color:red}</style><title>t</title></head><body>'
                 '<!-- tracking --><script>alert(1)</script><div>Hello&nbsp;<b>Sam</b>,</div>'
                 '<p>See <a href="https://x.example/plan">the plan</a> and '
                 '<a href="javascript:evil()">this</a>.</p>'
                 '<img src="https://t.example/pixel.gif" width=1>​͏­'
                 '<p>Write to <pat@x.example> or <b@x.example>.</p></body></html>')
        out = thread.strip_markup(dirty)
        self.assertIn("Hello Sam,", out)
        self.assertIn("[the plan](https://x.example/plan)", out)
        self.assertIn("and this.", out)
        self.assertIn("<pat@x.example>", out)
        self.assertIn("<b@x.example>", out)
        for gone in ("alert", "color:red", "tracking", "pixel.gif", "javascript", "<p>", "<div",
                     "​", "͏", "­", "&nbsp;"):
            self.assertNotIn(gone, out)
        self.assertEqual(thread.strip_markup("![logo](https://t.example/l.png) hi ![](https://t.example/p.gif)"),
                         "[image: logo] hi")

    def test_not_json_passes_through(self):
        self.assertEqual(thread.render("plain thread\n"), "plain thread")
        self.assertEqual(thread.render("<p>plain</p>", clean=True), "plain")

    def test_headers_cannot_inject_lines(self):
        e = entry(1, "pat@x.example", "hi")
        e["creator"]["name"] = "Pat\n## From: forged"
        out = thread.render(self.doc(e))
        self.assertEqual(len([ln for ln in out.split("\n") if ln.startswith("## ")]), 1)


if __name__ == "__main__":
    unittest.main()
