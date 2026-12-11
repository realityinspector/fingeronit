"""lib/onboard.py: the one-time Gmail setup page. A fake root with a stub
bin/fingeronit stands in for the real one; nothing touches a real login."""
import builtins
import http.client
import importlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "lib")
sys.path.insert(0, LIB)

ME = "me.myself@example.com"
PARTNER = "partner.person@example.org"
CLIENT = json.dumps({"installed": {"client_id": "123.apps.googleusercontent.com", "client_secret": "S3CRET",
                                   "project_id": "fingeronit-4711",
                                   "redirect_uris": ["http://localhost"]}})

STUB = r'''#!/bin/bash
root="$(cd "$(dirname "$0")/.." && pwd)"
case "$1" in
  login)
    printf '%s\n' "$*" > "$root/login-args"
    cp "$5" "$root/client-seen.json"
    mkdir -p "$root/var/instances/temp"
    : > "$root/var/instances/temp/sealed.box"
    printf 'gmail\n' > "$root/var/instances/temp/provider"
    ;;
  doctor)
    printf 'fingeronit test\n\n  ok    private participants: x\n  warn  something else\n  FAIL  libexec/hey is missing\n'
    ;;
esac
'''


def make_root():
    root = tempfile.mkdtemp(prefix="fo-onboard-")
    os.makedirs(os.path.join(root, "bin"))
    fo = os.path.join(root, "bin", "fingeronit")
    with open(fo, "w") as f:
        f.write(STUB)
    os.chmod(fo, 0o700)
    return root


def read(path):
    with open(path) as f:
        return f.read()


class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = make_root()
        os.environ["FINGERONIT_ONBOARD_ROOT"] = cls.root
        import onboard
        cls.ob = onboard

    def setUp(self):
        # Http reloads the module with its own root; these tests use theirs.
        self.ob.ROOT = self.root

    def test_client_file_kinds(self):
        self.assertEqual(self.ob.client_info(CLIENT), ("123.apps.googleusercontent.com", "fingeronit-4711"))
        for bad, word in (("nope", ".json"), ('{"web": {"client_id": "x"}}', "Desktop app"),
                          ('{"installed": {"client_id": "x"}}', "Download it again"), ("[]", "not the file")):
            with self.assertRaises(ValueError) as e:
                self.ob.client_info(bad)
            self.assertIn(word, str(e.exception))

    def test_private_line(self):
        self.assertEqual(self.ob.private_line([ME, " Partner.Person@Example.org "]),
                         "private_participants = %s, %s" % (ME, PARTNER))
        for bad in ([ME, ""], [ME, ME], [ME, "not an address"], [ME, "a@b"], [ME, "x@example.com, y@example.com"]):
            with self.assertRaises(ValueError):
                self.ob.private_line(bad)

    def test_write_private_keeps_the_rest_and_is_private(self):
        path = os.path.join(self.root, "lockenv.local.cfg")
        with open(path, "w") as f:
            f.write("agent_draft_folders = /x\nprivate_participants = old@example.com, older@example.com\n")
        self.ob.write_private(self.ob.private_line([ME, PARTNER]))
        text = read(path)
        self.assertIn("agent_draft_folders = /x", text)
        self.assertNotIn("old@example.com", text)
        self.assertEqual(text.count("private_participants"), 1)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(self.ob.current_private(), [ME, PARTNER])


class Http(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        os.environ["FINGERONIT_ONBOARD_ROOT"] = self.root
        import onboard
        self.ob = importlib.reload(onboard)
        self.urls = []
        orig = builtins.print
        devnull = open(os.devnull, "w")
        self.addCleanup(devnull.close)

        def spy(*a, **k):
            for x in a:
                if isinstance(x, str) and "into it: " in x:
                    self.urls.append(x.split("into it: ")[-1])
            return orig(*a, file=devnull)
        builtins.print = spy
        self.addCleanup(setattr, builtins, "print", orig)
        self.t = threading.Thread(target=lambda: self.ob.serve(open_browser=False), daemon=True)
        self.t.start()
        for _ in range(100):
            if self.urls:
                break
            time.sleep(0.05)
        url = self.urls[0]
        self.port = int(url.split(":")[2].split("/")[0])
        self.token = url.split("/")[3]

    def tearDown(self):
        self.req("POST", "quit")
        self.t.join(10)

    def req(self, method, what, body="", host=None, header=True, token=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        if header:
            h["X-Fingeronit"] = "1"
        c.request(method, "/%s/%s" % (token or self.token, what), body=body.encode(), headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        if data and r.getheader("Content-Type", "").startswith("application/json"):
            return r.status, json.loads(data)
        return r.status, data

    def state(self):
        return self.req("GET", "state")[1]

    def test_page_and_state(self):
        code, page = self.req("GET", "")
        self.assertEqual(code, 200)
        self.assertIn(b"Set up fingeronit", page)
        s = self.state()
        self.assertFalse(s["signed_in"])
        self.assertFalse(s["client"])

    def test_strangers_get_404(self):
        self.assertEqual(self.req("GET", "", token="wrong")[0], 404)
        self.assertEqual(self.req("GET", "state", host="evil.example:%d" % self.port)[0], 404)
        self.assertEqual(self.req("POST", "private", json.dumps({"me": ME, "partner": PARTNER}), header=False)[0], 404)
        self.assertFalse(os.path.exists(os.path.join(self.root, "lockenv.local.cfg")))
        self.assertEqual(self.req("POST", "rm-rf")[0], 404)

    def test_whole_flow(self):
        code, d = self.req("POST", "login")
        self.assertEqual(code, 400)
        self.assertIn("key file first", d["error"])
        code, d = self.req("POST", "client", "not json")
        self.assertEqual(code, 400)
        code, d = self.req("POST", "client", CLIENT)
        self.assertEqual((code, d["project"]), (200, "fingeronit-4711"))
        self.assertTrue(self.state()["client"])
        code, d = self.req("POST", "private", json.dumps({"me": ME, "partner": "nope"}))
        self.assertEqual(code, 400)
        code, d = self.req("POST", "private", json.dumps({"me": ME, "partner": PARTNER}))
        self.assertEqual(code, 200)
        self.assertEqual(self.state()["private"], [ME, PARTNER])
        code, d = self.req("POST", "login")
        self.assertEqual(code, 200)
        for _ in range(100):
            s = self.state()
            if s["login"]["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(s["login"]["state"], "done")
        self.assertTrue(s["signed_in"])
        self.assertEqual(s["provider"], "gmail")
        args = read(os.path.join(self.root, "login-args")).split()
        self.assertEqual(args[:3], ["login", "--provider", "gmail"])
        self.assertEqual(args[-1], "temp")
        self.assertEqual(json.loads(read(os.path.join(self.root, "client-seen.json")))["installed"]["client_secret"],
                         "S3CRET")
        # The temp copy of the key is gone once signed in; the state never carries it.
        self.assertFalse(os.path.exists(args[4]))
        self.assertNotIn("S3CRET", json.dumps(s))
        code, d = self.req("POST", "login")
        self.assertEqual(code, 400)
        code, d = self.req("POST", "doctor")
        self.assertEqual([l["level"] for l in d["lines"]], ["ok", "warn", "FAIL"])


if __name__ == "__main__":
    unittest.main()
