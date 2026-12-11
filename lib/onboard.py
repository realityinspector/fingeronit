"""fingeronit onboarding: a one-time page on this Mac that sets up Gmail.

Started by `./fingeronit.sh onboard` in Terminal. It serves one page on
127.0.0.1 at a random port and a random secret path, opens it in the browser,
and walks through: build, your own Google key (an OAuth "Desktop app" client),
your private people, then sign-in. Sign-in and the seal still happen in the
Terminal that started this (Google's page in the browser, then Touch ID), by
running `bin/fingeronit login --provider gmail --client FILE` there.

The page can do only those few things. It never sees mail, keys or tokens: the
client file passes through a private temp folder to `fingeronit login`, which
keeps its own copy sealed, and the temp copy is overwritten and removed.
Anything that is not the page, from the right Host, with the secret path and
the X-Fingeronit header, gets a 404. It closes itself when done, or after 45
minutes with no visits. Standard library only (macOS's own Python 3.9).
"""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("FINGERONIT_ONBOARD_ROOT") or os.path.dirname(HERE)
sys.path.insert(0, HERE)
from private import norm_addr  # noqa: E402

FO = os.path.join(ROOT, "bin", "fingeronit")
NAME = "temp"
IDLE = 45 * 60
MAX_BODY = 65536
ADDRESS = re.compile(r"^[^@\s<>\"',;]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def instance_dir():
    return os.path.join(ROOT, "var", "instances", NAME)


def local_cfg():
    return os.path.join(ROOT, "lockenv.local.cfg")


# ---------------------------------------------------------------- the steps

def client_info(text):
    """(client_id, project_id) of a Google Desktop app client file, or raise ValueError
    with words a person can act on."""
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("That is not the file Google gave you. It should end in .json.")
    if not isinstance(data, dict):
        raise ValueError("That is not the file Google gave you.")
    if "web" in data:
        raise ValueError("That key is the wrong kind (Web application). Make a new one and choose Desktop app.")
    c = data.get("installed")
    if not isinstance(c, dict) or not c.get("client_id") or not c.get("client_secret"):
        raise ValueError("That file is not a Google Desktop app key. Download it again from the Clients page.")
    return str(c["client_id"]), str(c.get("project_id") or "")


def private_line(addresses):
    """The private_participants line for these addresses, or raise ValueError."""
    out = []
    for a in addresses:
        a = (a or "").strip()
        if not a:
            continue
        if not ADDRESS.match(a) or norm_addr(a) is None:
            raise ValueError("%s does not look like an email address." % a)
        if a.lower() not in out:
            out.append(a.lower())
    if len(out) < 2:
        raise ValueError("Add both addresses: yours and your partner's.")
    return "private_participants = " + ", ".join(out)


def write_private(line):
    """Put the line in lockenv.local.cfg (yours, not in git, mode 600), replacing an
    earlier private_participants line and keeping everything else."""
    path = local_cfg()
    old = []
    if os.path.exists(path):
        if os.path.islink(path):
            raise ValueError("lockenv.local.cfg is a link; not touching it.")
        with open(path) as f:
            old = f.read().splitlines()
    else:
        old = ["# Your own fingeronit settings. Not in git. Read after lockenv.cfg, so a line",
               "# here wins."]
    keep = [l for l in old if not re.match(r"^\s*private_participants\s*=", l)]
    keep.append(line)
    tmp = path + ".onboard.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(keep) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def current_private():
    path = local_cfg()
    if not os.path.exists(path):
        return []
    with open(path) as f:
        for l in f:
            m = re.match(r"^\s*private_participants\s*=(.*)$", l)
            if m:
                return [a.strip() for a in m.group(1).split(",") if a.strip()]
    return []


def shred(path):
    try:
        size = os.path.getsize(path)
        with open(path, "r+b") as f:
            f.write(os.urandom(size))
            f.flush()
            os.fsync(f.fileno())
        os.remove(path)
    except OSError:
        pass


def tools_ready():
    return subprocess.run(["/usr/bin/xcode-select", "-p"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0 and shutil.which("swiftc") is not None


def built():
    return all(os.access(os.path.join(ROOT, "bin", b), os.X_OK) for b in ("finger-touch", "finger-seal"))


def provider():
    try:
        with open(os.path.join(instance_dir(), "provider")) as f:
            return f.read().strip()
    except OSError:
        return ""


def signed_in():
    return os.path.exists(os.path.join(instance_dir(), "sealed.box"))


# ---------------------------------------------------------------- jobs run for the page

class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.build = {"state": "idle", "tail": ""}
        self.login = {"state": "idle", "message": ""}
        self.client = None  # path of the private temp copy
        self.client_dir = tempfile.mkdtemp(prefix="fingeronit-onboard.")
        os.chmod(self.client_dir, 0o700)

    def run_build(self):
        with self.lock:
            if self.build["state"] == "running":
                return
            self.build = {"state": "running", "tail": ""}

        def go():
            p = subprocess.Popen([os.path.join(ROOT, "bin", "build")], cwd=ROOT, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            lines = []
            for line in p.stdout:
                lines.append(line.rstrip())
                with self.lock:
                    self.build["tail"] = "\n".join(lines[-6:])
            p.wait()
            with self.lock:
                self.build["state"] = "done" if p.returncode == 0 and built() else "failed"
        threading.Thread(target=go, daemon=True).start()

    def save_client(self, text):
        client_info(text)
        if self.client:
            shred(self.client)
        path = os.path.join(self.client_dir, "client.json")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        self.client = path

    def run_login(self):
        with self.lock:
            if self.login["state"] == "running":
                return
            if not self.client:
                raise ValueError("Add your Google key file first (step 3).")
            self.login = {"state": "running", "message": ""}
        client = self.client

        def go():
            # In the Terminal that started this page: it needs that terminal for Touch ID.
            sys.stdout.write("\n--- Signing in to Gmail. Look for the browser, then Touch ID. ---\n")
            sys.stdout.flush()
            p = subprocess.run([FO, "login", "--provider", "gmail", "--client", client, NAME], cwd=ROOT)
            ok = p.returncode == 0 and signed_in()
            with self.lock:
                self.login = {"state": "done" if ok else "failed",
                              "message": "" if ok else "Sign-in did not finish. The Terminal window says why. "
                                                       "You can try again."}
            if ok:
                shred(client)
                self.client = None
        threading.Thread(target=go, daemon=True).start()

    def run_doctor(self):
        p = subprocess.run([FO, "doctor", NAME], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True)
        lines = [l.strip() for l in p.stdout.splitlines() if re.match(r"^\s+(ok|warn|FAIL)\s", l)]
        return [{"level": l.split()[0], "text": l.split(None, 1)[1] if " " in l else ""} for l in lines]

    def cleanup(self):
        if self.client:
            shred(self.client)
        try:
            os.rmdir(self.client_dir)
        except OSError:
            pass


def open_desk():
    """A new Terminal window running the desk, so agents can ask."""
    cmd = "cd %s && ./fingeronit.sh desk" % shell_quote(ROOT)
    script = 'tell application "Terminal"\n activate\n do script %s\nend tell' % json.dumps(cmd)
    subprocess.run(["/usr/bin/osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def shell_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def state(jobs):
    with jobs.lock:
        return {
            "tools": tools_ready(),
            "built": built(),
            "build": dict(jobs.build),
            "client": jobs.client is not None,
            "private": current_private(),
            "signed_in": signed_in(),
            "provider": provider(),
            "login": dict(jobs.login),
        }


# ---------------------------------------------------------------- the server

class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, token):
        super().__init__(("127.0.0.1", 0), Handler)
        self.token = token
        self.jobs = Jobs()
        self.last = time.time()
        self.done = threading.Event()


class Handler(BaseHTTPRequestHandler):
    server_version = "fingeronit"
    sys_version = ""

    def log_message(self, *a):
        pass

    def deny(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def allowed(self):
        host = self.headers.get("Host", "")
        if host not in ("127.0.0.1:%d" % self.server.server_port, "localhost:%d" % self.server.server_port):
            return None
        prefix = "/" + self.server.token + "/"
        if not self.path.startswith(prefix):
            return None
        return self.path[len(prefix):].split("?", 1)[0]

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' data:; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        what = self.allowed()
        if what is None:
            return self.deny()
        self.server.last = time.time()
        if what == "":
            return self.send(200, PAGE.encode(), "text/html; charset=utf-8")
        if what == "state":
            return self.send(200, state(self.server.jobs))
        return self.deny()

    def do_POST(self):
        what = self.allowed()
        # A custom header: a page on another site cannot send it without a CORS
        # preflight, and this server answers none.
        if what is None or self.headers.get("X-Fingeronit") != "1":
            return self.deny()
        self.server.last = time.time()
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self.send(413, {"ok": False, "error": "That file is too big to be a Google key."})
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        jobs = self.server.jobs
        try:
            if what == "build":
                jobs.run_build()
            elif what == "tools":
                subprocess.Popen(["/usr/bin/xcode-select", "--install"], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            elif what == "client":
                jobs.save_client(raw)
                cid, project = client_info(raw)
                return self.send(200, {"ok": True, "project": project})
            elif what == "private":
                body = json.loads(raw or "{}")
                write_private(private_line([body.get("me"), body.get("partner")]))
            elif what == "login":
                if signed_in():
                    raise ValueError("Already signed in.")
                jobs.run_login()
            elif what == "doctor":
                return self.send(200, {"ok": True, "lines": jobs.run_doctor()})
            elif what == "desk":
                open_desk()
            elif what == "quit":
                self.send(200, {"ok": True})
                self.server.done.set()
                return
            else:
                return self.deny()
        except ValueError as e:
            return self.send(400, {"ok": False, "error": str(e)})
        return self.send(200, {"ok": True})


def serve(open_browser=True):
    token = secrets.token_urlsafe(24)
    srv = Server(token)
    url = "http://127.0.0.1:%d/%s/" % (srv.server_port, token)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("fingeronit setup is open in your browser. Keep this window open until it says you are done.")
    print("If the browser did not open, copy this into it: %s" % url)
    sys.stdout.flush()
    if open_browser:
        subprocess.run(["/usr/bin/open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while not srv.done.wait(2):
            if time.time() - srv.last > IDLE:
                print("\nClosed after 45 minutes with nothing happening. Run ./fingeronit.sh onboard to go on.")
                break
    except KeyboardInterrupt:
        print()
    srv.shutdown()
    srv.jobs.cleanup()
    print("Setup page closed.")
    return srv


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Set up fingeronit</title>
<style>
:root{--ink:#1d1d1f;--soft:#6e6e73;--line:#e5e5ea;--bg:#f5f5f7;--card:#fff;--ok:#1a7f37;--go:#0066cc;--bad:#b42318}
@media (prefers-color-scheme:dark){:root{--ink:#f5f5f7;--soft:#a1a1a6;--line:#38383a;--bg:#000;--card:#1c1c1e;--go:#2997ff;--ok:#30d158;--bad:#ff6961}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.5 -apple-system,BlinkMacSystemFont,"Helvetica Neue",sans-serif}
main{max-width:640px;margin:0 auto;padding:48px 20px 80px}h1{font-size:32px;margin:0 0 6px;letter-spacing:-.02em}
.lead{color:var(--soft);margin:0 0 32px}.step{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:22px 24px;margin:0 0 14px}
.step h2{font-size:19px;margin:0;display:flex;gap:12px;align-items:center}.n{flex:none;width:28px;height:28px;border-radius:50%;border:1.5px solid var(--line);display:grid;place-items:center;font-size:14px;color:var(--soft)}
.done .n{background:var(--ok);border-color:var(--ok);color:#fff}.done .n::after{content:"✓"}.done .n span{display:none}
.body{margin-top:14px}.step.closed .body{display:none}.step.done.closed h2{color:var(--soft)}
button{font:inherit;font-weight:600;border:0;border-radius:10px;padding:10px 18px;background:var(--go);color:#fff;cursor:pointer}button:disabled{opacity:.45;cursor:default}
button.quiet{background:transparent;color:var(--go);padding:10px 4px}input{font:inherit;width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);margin:4px 0 12px}
ol.g{padding-left:22px;margin:8px 0}ol.g li{margin:0 0 12px}a{color:var(--go)}code,.mono{font:14px ui-monospace,Menlo,monospace}
.drop{border:2px dashed var(--line);border-radius:14px;padding:28px;text-align:center;color:var(--soft);cursor:pointer}.drop.over{border-color:var(--go);color:var(--go)}
.msg{margin:10px 0 0;font-size:15px}.msg.bad{color:var(--bad)}.msg.ok{color:var(--ok)}pre{white-space:pre-wrap;font:12px ui-monospace,Menlo,monospace;color:var(--soft);margin:10px 0 0}
.tip{font-size:15px;color:var(--soft)}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.check{list-style:none;padding:0;margin:8px 0 0}.check li{font-size:15px;margin:4px 0}
.lvl-ok::before{content:"✓ ";color:var(--ok)}.lvl-warn::before{content:"• ";color:var(--soft)}.lvl-FAIL::before{content:"✕ ";color:var(--bad)}
</style></head><body><main>
<h1>Set up fingeronit</h1>
<p class="lead">fingeronit lets an AI helper read the email you allow, one request at a time, and only after you touch the fingerprint sensor. About 15 minutes, once.</p>

<section class="step" id="s-tools"><h2><span class="n"><span>1</span></span>Apple's developer tools</h2><div class="body">
<p>fingeronit needs Apple's free command line tools. Click below; a window asks to install them. It takes a few minutes.</p>
<div class="row"><button onclick="post('tools')">Install the tools</button><span class="tip">This page notices when they are done.</span></div></div></section>

<section class="step" id="s-build"><h2><span class="n"><span>2</span></span>Get fingeronit ready</h2><div class="body">
<p>This prepares fingeronit on this Mac. About a minute.</p><button id="b-build" onclick="post('build')">Get it ready</button><pre id="build-tail"></pre><p class="msg" id="build-msg"></p></div></section>

<section class="step" id="s-key"><h2><span class="n"><span>3</span></span>Make your own Google key</h2><div class="body">
<p>Google asks each person to make their own small "key" so fingeronit can read (never send or delete) your Gmail. Each link below opens the right Google page. Sign in with the Gmail you want to use.</p>
<label>Your Gmail address<input id="gmail" type="email" placeholder="you@gmail.com" autocomplete="email"></label>
<ol class="g">
<li><a target="_blank" rel="noopener" href="https://console.cloud.google.com/projectcreate">Make a project</a>. Name it <b>fingeronit</b>, click <b>Create</b>. Wait a moment until it is ready.</li>
<li><a target="_blank" rel="noopener" href="https://console.cloud.google.com/apis/library/gmail.googleapis.com">Turn on Gmail for it</a>: click <b>Enable</b>.</li>
<li><a target="_blank" rel="noopener" href="https://console.cloud.google.com/auth/branding">Set up the sign-in screen</a>: click <b>Get started</b>. App name <b>fingeronit</b>, support email <span class="who">your Gmail</span>. Audience: <b>External</b>. Contact email: <span class="who">your Gmail</span>. Agree, then <b>Create</b>.</li>
<li><a target="_blank" rel="noopener" href="https://console.cloud.google.com/auth/audience">Let yourself in</a>: under <b>Test users</b>, click <b>Add users</b>, type <span class="who">your Gmail</span>, <b>Save</b>.</li>
<li><a target="_blank" rel="noopener" href="https://console.cloud.google.com/auth/clients/create">Make the key</a>: Application type <b>Desktop app</b>, name <b>fingeronit</b>, <b>Create</b>. Then click <b>Download JSON</b> (it lands in Downloads).</li>
</ol>
<p class="tip">Google may call the app "unverified". That is expected: it is your own app, and only you use it.</p>
<div class="drop" id="drop" onclick="document.getElementById('file').click()">Drop the downloaded file here, or click to choose it<br><span class="tip">It is named like client_secret_….json</span></div>
<input id="file" type="file" accept=".json,application/json" hidden>
<p class="msg" id="key-msg"></p></div></section>

<section class="step" id="s-private"><h2><span class="n"><span>4</span></span>Keep your private mail private</h2><div class="body">
<p>Email only between you and your partner is never shown to the AI helper. Add both addresses.</p>
<label>Your email<input id="me" type="email" placeholder="you@gmail.com"></label>
<label>Your partner's email<input id="partner" type="email" placeholder="partner@example.com"></label>
<button onclick="savePrivate()">Save</button><p class="msg" id="private-msg"></p></div></section>

<section class="step" id="s-login"><h2><span class="n"><span>5</span></span>Sign in to Gmail</h2><div class="body">
<p>Click below. Google's sign-in opens in your browser: choose your Gmail, then <b>Continue</b> (if it says "Google hasn't verified this app", click <b>Continue</b> there too) and allow <b>read</b> access. Then touch the fingerprint sensor when your Mac asks; that locks the sign-in away.</p>
<button id="b-login" onclick="login()">Sign in</button><p class="msg" id="login-msg"></p></div></section>

<section class="step" id="s-done"><h2><span class="n"><span>6</span></span>All set</h2><div class="body">
<ul class="check" id="doctor"></ul>
<p>To let your AI helper ask, open the <b>desk</b> and leave its window open. Each request shows what it wants; you touch the sensor to allow it.</p>
<div class="row"><button onclick="post('desk')">Open the desk</button><button class="quiet" onclick="finish()">Close this setup</button></div>
<p class="tip">Every 7 days Google asks you to sign in again while your app is in testing. That is Google's rule, not a problem.</p>
<p class="msg" id="bye"></p></div></section>
</main>
<script>
const base = location.pathname;
async function post(what, body){
  const r = await fetch(base + what, {method:"POST", headers:{"X-Fingeronit":"1","Content-Type":"application/json"}, body: body||""});
  let d = {}; try { d = await r.json(); } catch(e) {}
  if (!r.ok && !d.error) d.error = "That did not work. Try again.";
  refresh(); return d;
}
function msg(id, text, kind){ const e=document.getElementById(id); e.textContent=text||""; e.className="msg "+(kind||""); }
function mark(id, done, open){ const s=document.getElementById(id); s.classList.toggle("done", done); s.classList.toggle("closed", !open); }
let doctorShown = false;
async function refresh(){
  const r = await fetch(base + "state"); if (!r.ok) return; const s = await r.json();
  const toolsDone = s.tools || s.built, builtDone = s.built, keyDone = s.client || s.signed_in,
        privDone = s.private.length >= 2, loginDone = s.signed_in;
  let open = !toolsDone ? "s-tools" : !builtDone ? "s-build" : !keyDone ? "s-key" : !privDone ? "s-private" : !loginDone ? "s-login" : "s-done";
  mark("s-tools", toolsDone, open==="s-tools"); mark("s-build", builtDone, open==="s-build");
  mark("s-key", keyDone, open==="s-key"); mark("s-private", privDone, open==="s-private");
  mark("s-login", loginDone, open==="s-login"); mark("s-done", loginDone, open==="s-done");
  document.getElementById("b-build").disabled = s.build.state==="running";
  document.getElementById("build-tail").textContent = s.build.state==="running" ? s.build.tail : "";
  msg("build-msg", s.build.state==="failed" ? "That did not finish. The Terminal window or the lines above say why; click to try again." : "", "bad");
  document.getElementById("b-login").disabled = s.login.state==="running" || !keyDone || !privDone;
  if (s.login.state==="running") msg("login-msg", "Finish in your browser, then touch the sensor when your Mac asks…");
  else if (s.login.state==="failed") msg("login-msg", s.login.message, "bad");
  if (s.private.length && !document.getElementById("me").value){ document.getElementById("me").value = s.private[0]; document.getElementById("partner").value = s.private[1]||""; }
  if (s.signed_in && s.provider && s.provider!=="gmail") msg("login-msg", "This Mac is already signed in to " + s.provider + ".", "bad");
  if (loginDone && !doctorShown){ doctorShown = true; const d = await post("doctor");
    document.getElementById("doctor").innerHTML = "";
    for (const l of (d.lines||[])) if (l.level!=="warn" || /private|gmail|keeper/.test(l.text)) {
      const li = document.createElement("li"); li.className = "lvl-"+l.level; li.textContent = l.text; document.getElementById("doctor").appendChild(li); } }
}
document.getElementById("gmail").addEventListener("input", e => {
  for (const w of document.querySelectorAll(".who")) w.textContent = e.target.value || "your Gmail";
  if (!document.getElementById("me").value) document.getElementById("me").value = e.target.value; });
async function sendFile(f){
  if (!f) return; if (f.size > 65536) return msg("key-msg", "That file is too big to be a Google key.", "bad");
  const d = await post("client", await f.text());
  msg("key-msg", d.ok ? "Got it" + (d.project ? " (project " + d.project + ")" : "") + "." : (d.error||"That did not work."), d.ok ? "ok" : "bad");
}
const drop = document.getElementById("drop");
drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); sendFile(e.dataTransfer.files[0]); });
document.getElementById("file").addEventListener("change", e => sendFile(e.target.files[0]));
async function savePrivate(){
  const d = await post("private", JSON.stringify({me: document.getElementById("me").value, partner: document.getElementById("partner").value}));
  msg("private-msg", d.ok ? "Saved." : (d.error||""), d.ok ? "ok" : "bad");
}
async function login(){ const d = await post("login"); if (d.error) msg("login-msg", d.error, "bad"); }
async function finish(){ await post("quit"); document.getElementById("bye").textContent = "Setup is closed. You can close this tab."; clearInterval(timer); }
const timer = setInterval(refresh, 2000); refresh();
</script></body></html>
"""


if __name__ == "__main__":
    serve()
