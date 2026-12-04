#!/usr/bin/env python3
"""fingeronit attachments: an agent asks for the attachments of one thread.

The thread must be one an approved ask sent the agent. Your human approves the
fetch with Touch ID at the desk, sees each file's name, size and hash, and only
then are the files copied where the agent can read them.

  from-args ARGS...            flags -> request JSON
  check                        request JSON on stdin -> checked JSON
  stage SHOWN                  checked JSON on stdin -> the same, or refused if the
                               thread was never shown to the agent
  reason CODE|-                job JSON on stdin -> one line for Touch ID / the audit
  describe                     job JSON on stdin -> what your human reads first
  collect SRC DEST             every regular file under SRC moved into DEST, named
                               safely; repeats of the same bytes kept once
  files DIR                    job JSON on stdin -> the answer JSON for DIR
  show                         answer JSON on stdin -> what your human reviews
  not-shown ID                 the refusal for a thread the agent may not have (exit 2)
Exit 2 with {"ok": false, "refused": ...} on a refusal.
"""
import hashlib
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from job import Refused, check_purpose  # noqa: E402

THREAD = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SHOWN_DAYS = 30
MAX_FILES = 50


def refuse(msg):
    print(json.dumps({"ok": False, "refused": msg}))
    sys.exit(2)


def from_args(argv):
    req, i = {}, 0
    while i < len(argv):
        a = argv[i]
        if a in ("--purpose", "--thread"):
            if i + 1 >= len(argv):
                raise Refused("%s needs a value" % a)
            key = a[2:]
            if key in req:
                raise Refused("give %s once" % a)
            req[key] = argv[i + 1]
            i += 2
            continue
        raise Refused("unknown flag %r (fingeronit attachments --help lists them)" % a)
    return req


def check(req):
    if not isinstance(req, dict):
        raise Refused("a request is an object with purpose and thread")
    extra = set(req) - {"purpose", "thread"}
    if extra:
        raise Refused("unknown field %s" % ", ".join(sorted(extra)))
    purpose = check_purpose(req.get("purpose"))
    thread = req.get("thread")
    if isinstance(thread, int) and not isinstance(thread, bool):
        thread = str(thread)
    if not isinstance(thread, str) or not THREAD.match(thread.strip()):
        raise Refused("--thread ID is required: a thread id an approved ask sent you")
    return {"purpose": purpose, "thread": thread.strip()}


def recent(path, seconds, now):
    out = []
    try:
        with open(path) as f:
            for line in f:
                t, _, v = line.strip().partition(" ")
                if t.isdigit() and now - int(t) < seconds:
                    out.append(v)
    except OSError:
        pass
    return out


def not_shown(thread):
    """The one refusal for a thread the agent may not have: never shown, or (the
    desk finds) every message in it is among your private participants."""
    return "thread %s was never sent to you by an approved ask (in the last %d days)" % (thread, SHOWN_DAYS)


def stage(job, shown, now=None):
    now = int(now if now is not None else time.time())
    job = check(job)
    if job["thread"] not in recent(shown, SHOWN_DAYS * 86400, now):
        raise Refused(not_shown(job["thread"]))
    return job


def reason(job, code, lazy=False):
    s = "agent attachments: thread %s" % job["thread"]
    if lazy:
        s = "Send agent now: the attachments of thread %s" % job["thread"]
    if code != "-":
        s = "[%s] %s" % (code, s)
    return s[:200]


def describe(job):
    return "\n".join([
        "Purpose:  " + job["purpose"],
        "  The attachments of thread %s (a thread an approved ask already sent the agent)." % job["thread"],
        "  You see each file's name, size and hash before any of it goes to the agent.",
    ])


def safe_name(name):
    name = "".join(ch for ch in name if ch.isprintable() and ch not in "/\\")
    name = name.strip().lstrip(".") or "attachment"
    return name[:200]


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(src, dest):
    """Move every regular file under src into dest. A file with the same bytes as
    one already there is dropped; a different file with a taken name becomes
    'name (2).ext'. Links and anything not a regular file are left behind."""
    os.makedirs(dest, mode=0o700, exist_ok=True)
    have = {}
    for f in os.listdir(dest):
        p = os.path.join(dest, f)
        if os.path.isfile(p) and not os.path.islink(p):
            have[sha256_of(p)] = f
    kept = 0
    for root, dirs, files in os.walk(src, followlinks=False):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            digest = sha256_of(p)
            if digest in have:
                os.unlink(p)
                continue
            if kept + len(have) >= MAX_FILES:
                os.unlink(p)
                continue
            name = safe_name(f)
            stem, ext = os.path.splitext(name)
            target, k = os.path.join(dest, name), 2
            while os.path.exists(target):
                target = os.path.join(dest, "%s (%d)%s" % (stem, k, ext))
                k += 1
            os.rename(p, target)
            os.chmod(target, 0o600)
            have[digest] = os.path.basename(target)
            kept += 1
    return kept


def files(job, d):
    out = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        if os.path.isfile(p) and not os.path.islink(p):
            out.append({"name": f, "path": p, "bytes": os.path.getsize(p), "sha256": sha256_of(p)})
    return {"ok": True, "purpose": job["purpose"], "thread": job["thread"], "folder": d, "files": out,
            "note": "Approved once, for this purpose only. The files are yours to read; "
                    "do not move them out of your human's home folder."}


def human_size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def show(ans):
    if not ans.get("files"):
        return "  Thread %s has no attachments." % ans.get("thread")
    lines = ["  Thread %s, %d file%s:" % (ans["thread"], len(ans["files"]), "" if len(ans["files"]) == 1 else "s")]
    for f in ans["files"]:
        name = "".join(ch for ch in f["name"] if ch.isprintable())
        lines.append("    %s  (%s, sha256 %s)" % (name, human_size(f["bytes"]), f["sha256"][:16]))
    return "\n".join(lines)


def main(argv):
    if not argv:
        print(__doc__, file=sys.stderr)
        return 64
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "from-args":
            print(json.dumps(from_args(rest)))
        elif cmd == "check":
            try:
                req = json.loads(sys.stdin.read())
            except ValueError:
                raise Refused("the request is not JSON")
            print(json.dumps(check(req)))
        elif cmd == "stage":
            print(json.dumps(stage(json.loads(sys.stdin.read()), rest[0])))
        elif cmd == "reason":
            print(reason(json.loads(sys.stdin.read()), rest[0], rest[1:2] == ["lazy"]))
        elif cmd == "describe":
            print(describe(json.loads(sys.stdin.read())))
        elif cmd == "collect":
            print(collect(rest[0], rest[1]))
        elif cmd == "files":
            print(json.dumps(files(json.loads(sys.stdin.read()), rest[0])))
        elif cmd == "not-shown":
            refuse(not_shown(rest[0]))
        elif cmd == "show":
            print(show(json.loads(sys.stdin.read())))
        else:
            print("unknown command %s" % cmd, file=sys.stderr)
            return 64
    except Refused as e:
        refuse(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
