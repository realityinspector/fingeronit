"""fingeronit nudges: get your human's attention when an agent's request is waiting.

The desk runs this beside it. It watches the desk's queue and, for each request
nobody has answered, makes a macOS notification and the terminal bell: once when
the request arrives, again every few minutes, and a last time shortly before the
agent's own --wait runs out.

What a nudge says: the kind of request (ask, draft, sent or attach), its short id, and
nothing else. The purpose, addresses, subjects and bodies are never in it:
a notification can show on a locked screen, in a screen share or in a log.

The settings are your human's, in lockenv.cfg or lockenv.local.cfg. No request
can set them: this file never reads a request's job, only its kind and timing.

Usage (python3 -I nudge.py CMD ...):
  run DESKDIR CFG DESKPID    watch the queue until DESKPID is gone
  note DESKDIR ID ARRIVED    envelope JSON on stdin -> remember the request while it is on screen
  seen DESKDIR ID            the desk showed this request to your human
  done DESKDIR ID            the request was answered
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from job import cfg_lines  # noqa: E402

KINDS = ("ask", "draft", "sent", "attach")
ID = re.compile(r"^[0-9a-f]{16}$")
MODES = ("both", "notify", "bell", "off")
DEFAULTS = {"desk_nudge": "both", "desk_nudge_minutes": 3, "desk_nudge_final_seconds": 60}
# Code ceilings: a setting cannot make the desk silent about a request for hours
# or noisy every second.
MAX_MINUTES = 60
MAX_FINAL = 600
MAX_TRACKED = 5
SEEN_KEEP = 3600


def settings(cfg_path):
    out = dict(DEFAULTS)
    for line in cfg_lines(cfg_path):
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip().lower()
        if not sep:
            continue
        if key == "desk_nudge" and val in MODES + ("on", "quiet", "none"):
            out[key] = {"on": "both", "quiet": "off", "none": "off"}.get(val, val)
        elif key == "desk_nudge_minutes" and val.isdigit():
            out[key] = min(int(val), MAX_MINUTES)
        elif key == "desk_nudge_final_seconds" and val.isdigit():
            out[key] = min(int(val), MAX_FINAL)
    return out


def words(kind, rid, how, seconds=0):
    """The whole text of a nudge. Only the kind and the first six characters of
    the id go in: both come from fingeronit's own checks, never from the agent."""
    short = rid[:6]
    if how == "arrived":
        return "%s %s is waiting at your desk" % (kind, short)
    if how == "again":
        return "%s %s is still waiting (%d min)" % (kind, short, max(1, seconds // 60))
    return "%s %s times out in %d s" % (kind, short, max(0, seconds))


class Nudger:
    """Decides, once a second, which requests need a nudge. No clocks or files in
    here: tick() takes the time and the waiting requests, and returns messages."""

    def __init__(self):
        self.state = {}

    def tick(self, now, reqs, cfg):
        if cfg["desk_nudge"] == "off":
            self.state = {}
            return []
        out = []
        live = set()
        every = cfg["desk_nudge_minutes"] * 60
        final = cfg["desk_nudge_final_seconds"]
        for r in reqs:
            rid = r["id"]
            live.add(rid)
            st = self.state.setdefault(rid, {"last": None, "final": False})
            deadline = r["arrived"] + r["wait"]
            left = deadline - now
            if left <= 0:
                continue
            if st["last"] is None:
                st["last"] = now
                out.append(words(r["kind"], rid, "arrived"))
                continue
            # A last call, if there is room for it after the nudge before it.
            if final and not st["final"] and left <= final and deadline - final > st["last"]:
                st["final"] = True
                st["last"] = now
                out.append(words(r["kind"], rid, "final", int(left)))
                continue
            if every and now - st["last"] >= every and left > final and not st["final"]:
                st["last"] = now
                out.append(words(r["kind"], rid, "again", int(now - r["arrived"])))
        for rid in list(self.state):
            if rid not in live:
                del self.state[rid]
        return out


# ---------------------------------------------------------------- the queue

def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def whole(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def request_of(rid, d, arrived):
    """One waiting request, from an envelope or a note. None if it does not look right."""
    if not ID.match(rid) or not isinstance(d, dict):
        return None
    kind, wait, waiter = d.get("kind"), d.get("wait", 600), d.get("waiter")
    if kind not in KINDS or not whole(wait, 1, 3600) or not whole(waiter, 1, 99999999):
        return None
    if not alive(waiter):
        return None
    return {"id": rid, "kind": kind, "wait": wait, "arrived": arrived}


def read_json(path):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read(700000))
    except (OSError, ValueError):
        return None


def waiting(desk_dir):
    """Requests in the queue and requests on screen. Only the kind, the wait and
    the waiter's pid are read; the job is never looked at."""
    out = {}
    for sub in ("open", "in"):
        folder = os.path.join(desk_dir, sub)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            rid, ext = os.path.splitext(name)
            path = os.path.join(folder, name)
            if ext != ".json" or rid in out or os.path.islink(path):
                continue
            d = read_json(path)
            if isinstance(d, dict):
                job_free = {k: d.get(k) for k in ("kind", "wait", "waiter")}
                arrived = d.get("arrived")
                if not whole(arrived, 1, 10 ** 11):
                    try:
                        arrived = int(os.stat(path).st_mtime)
                    except OSError:
                        continue
                r = request_of(rid, job_free, arrived)
                if r:
                    out[rid] = r
    # An agent that floods the queue still raises at most this many nudges at once.
    return sorted(out.values(), key=lambda r: r["arrived"])[:MAX_TRACKED]


# ---------------------------------------------------------------- making noise

def ring(message):
    """The notification and the bell. FINGERONIT_NUDGE_CMD (your human's own
    environment, for tests) replaces the real notification."""
    mode = ring.mode
    if mode in ("both", "notify"):
        custom = os.environ.get("FINGERONIT_NUDGE_CMD")
        if custom:
            cmd = [custom, message]
        elif shutil.which("terminal-notifier"):
            cmd = ["terminal-notifier", "-title", "fingeronit", "-message", message]
        elif shutil.which("osascript"):
            # The message is only a kind, hex and numbers: nothing to escape.
            cmd = ["osascript", "-e", 'display notification "%s" with title "fingeronit"' % message]
        else:
            cmd = None
        if cmd:
            try:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
    if mode in ("both", "bell"):
        try:
            fd = os.open("/dev/tty", os.O_WRONLY | os.O_NOCTTY)
            try:
                os.write(fd, b"\a")
            finally:
                os.close(fd)
        except OSError:
            pass


ring.mode = "both"


def run(desk_dir, cfg_path, desk_pid, sleep=time.sleep):
    nudger, cfg, n = Nudger(), settings(cfg_path), 0
    while alive(desk_pid):
        if n % 5 == 0:
            cfg = settings(cfg_path)  # an edit in lockenv.local.cfg is picked up while the desk is open
        n += 1
        ring.mode = cfg["desk_nudge"]
        for message in nudger.tick(time.time(), waiting(desk_dir), cfg):
            ring(message)
        sleep(1)


# ---------------------------------------------------------------- the desk's marks

def mark_dir(desk_dir, sub):
    path = os.path.join(desk_dir, sub)
    if os.path.islink(path):
        return None
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def note(desk_dir, rid, arrived, raw):
    """Remember a request that has left the queue and is on screen: its kind,
    wait and waiter, never its job."""
    if not ID.match(rid) or not arrived.isdigit():
        return
    try:
        d = json.loads(raw)
    except ValueError:
        return
    if not isinstance(d, dict):
        return
    meta = {"kind": d.get("kind"), "wait": d.get("wait", 600), "waiter": d.get("waiter"),
            "arrived": int(arrived)}
    folder = mark_dir(desk_dir, "open")
    if folder is None:
        return
    tmp = os.path.join(folder, ".%s.tmp" % rid)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(meta, f)
    os.replace(tmp, os.path.join(folder, rid + ".json"))


def seen(desk_dir, rid):
    """The desk showed this request. The agent hears so if it times out."""
    folder = mark_dir(desk_dir, "seen")
    if folder is None or not ID.match(rid):
        return
    now = time.time()
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if now - os.lstat(path).st_mtime > SEEN_KEEP:
                os.unlink(path)
        except OSError:
            pass
    fd = os.open(os.path.join(folder, rid), os.O_WRONLY | os.O_CREAT, 0o600)
    os.close(fd)


def done(desk_dir, rid):
    if not ID.match(rid):
        return
    try:
        os.unlink(os.path.join(desk_dir, "open", rid + ".json"))
    except OSError:
        pass


def main(argv):
    if len(argv) < 3:
        sys.stderr.write(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "run" and len(argv) == 4 and argv[3].isdigit():
        run(argv[1], argv[2], int(argv[3]))
    elif cmd == "note" and len(argv) == 4:
        note(argv[1], argv[2], argv[3], sys.stdin.read(70000))
    elif cmd == "seen":
        seen(argv[1], argv[2])
    elif cmd == "done":
        done(argv[1], argv[2])
    else:
        sys.stderr.write("nudge.py: unknown command %s\n" % cmd)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
