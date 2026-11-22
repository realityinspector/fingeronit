"""fingeronit drafts: the one shape an agent's draft request may take.

An agent may leave a draft in the human's HEY drafts. It never sends: there is
no send flag here, and the desk only ever runs the provider with --draft.

The agent side checks a request before queueing it. The desk checks it again
from scratch, copies each attachment into a private folder (so the bytes the
human approves are the bytes that are attached), and shows everything.

Usage (python3 -I draft.py CMD ...):
  from-args ARGS...                agent flags -> request JSON (reads --body-file)
  check CFG                        request JSON on stdin -> checked JSON, or refusal (exit 2)
  stage CFG SHOWN DRAFTS STAGEDIR  request JSON on stdin -> checked JSON with staged copies
  describe                         checked JSON on stdin -> what the human reads
  reason CODE                      checked JSON on stdin -> the Touch ID line
  args                             checked JSON on stdin -> provider arguments, one per line
  result HEYJSON                   checked JSON on stdin -> the JSON the agent gets
  setbody FILE CFG                 checked JSON on stdin -> same, with the body from FILE
"""
import hashlib
import json
import os
import re
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from job import ADDRESS, Refused  # noqa: E402

CEILING = {"agent_draft_max_recipients": 20, "agent_draft_max_body": 100000,
           "agent_draft_max_files": 20, "agent_draft_max_mb": 25,
           "agent_drafts_per_hour": 20}
DEFAULTS = {"agent_draft_max_recipients": 10, "agent_draft_max_body": 20000,
            "agent_draft_max_files": 10, "agent_draft_max_mb": 25,
            "agent_drafts_per_hour": 5}
FIELDS = {"purpose", "to", "cc", "subject", "body", "attach", "reply_to_thread"}
THREAD = re.compile(r"^[0-9]{1,20}$")
SHOWN_DAYS = 30
HOME = os.path.expanduser("~")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Never attached, whatever the allowlist says.
DENIED = [os.path.join(HOME, p) for p in (".config", ".ssh", ".gnupg", ".aws", ".netrc",
                                           "Library/Keychains", "Library/Cookies")]
DENIED += [ROOT, "/private/var/fingeronit", "/etc"]
DENIED_PREFIX = ["/private/tmp/fingeronit-desk.", "/tmp/fingeronit-desk."]
F_GETPATH = 50  # macOS fcntl: the path of an open file


def limits_from(cfg_path):
    out: dict = dict(DEFAULTS)
    out["folders"] = []
    try:
        with open(cfg_path) as f:
            for line in f:
                key, sep, val = line.partition("=")
                key, val = key.strip(), val.strip()
                if not sep:
                    continue
                if key in CEILING and val.isdigit():
                    out[key] = max(1, min(int(val), CEILING[key]))
                elif key == "agent_draft_folders":
                    for p in val.split(":"):
                        p = p.strip()
                        if p:
                            out["folders"].append(os.path.realpath(os.path.expanduser(p)))
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- parsing

def from_args(argv):
    req = {"purpose": None, "to": [], "cc": [], "attach": []}
    body_file = None
    i = 0

    def value(flag):
        nonlocal i
        if i + 1 >= len(argv):
            raise Refused("%s needs a value" % flag)
        i += 1
        return argv[i]

    while i < len(argv):
        a = argv[i]
        if a in ("--purpose", "--subject", "--reply-to-thread"):
            key = a[2:].replace("-", "_")
            if req.get(key) is not None:
                raise Refused("give %s once" % a)
            req[key] = value(a)
        elif a in ("--to", "--cc"):
            req[a[2:]].append(value(a))
        elif a == "--attach":
            req["attach"].append(os.path.abspath(value(a)))
        elif a == "--body-file":
            if body_file is not None:
                raise Refused("give --body-file once")
            body_file = value(a)
        else:
            raise Refused("unknown flag %r (fingeronit draft --help lists them; there is no send)" % a)
        i += 1
    if body_file is None:
        raise Refused("--body-file PATH is required: the body, as plain text or Markdown")
    try:
        with open(body_file, "rb") as f:
            raw = f.read(CEILING["agent_draft_max_body"] * 4 + 1)
    except OSError as e:
        raise Refused("cannot read --body-file: %s" % e.strerror)
    try:
        req["body"] = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("--body-file must be UTF-8 text")
    return {k: v for k, v in req.items() if v is not None}


# ---------------------------------------------------------------- checking

def check_text(v, name, lo, hi, lines=False):
    if not isinstance(v, str):
        raise Refused("%s must be text" % name)
    v = v.replace("\r\n", "\n")
    if not lines:
        v = " ".join(v.split())
    if not v.strip() or len(v) < lo:
        raise Refused("%s is missing or too short" % name)
    if len(v) > hi:
        raise Refused("%s is too long: %d characters at most (it has %d)" % (name, hi, len(v)))
    ok = (lambda ch: ch.isprintable() or ch in "\n\t") if lines else str.isprintable
    if any(not ok(ch) for ch in v):
        raise Refused("%s must be plain text (no control characters)" % name)
    return v


def check_addresses(v, name):
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        raise Refused("%s is a list of addresses" % name)
    out = []
    for a in v:
        if not isinstance(a, str):
            raise Refused("%s takes full email addresses" % name)
        for one in a.split(","):
            one = one.strip()
            if not ADDRESS.match(one):
                raise Refused("%s needs full email addresses, one per flag (got %r). "
                              "No domains, wildcards or names." % (name, one))
            out.append(one.lower())
    return out


def under(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def place_ok(real, lim, shown_as):
    """real is a resolved path. Refuse it unless it sits in an allowed folder."""
    for d in DENIED:
        if under(real, os.path.realpath(d)) or under(real, d):
            raise Refused("%s is in a place that is never attached" % shown_as)
    if any(real.startswith(p) for p in DENIED_PREFIX):
        raise Refused("%s is in a place that is never attached" % shown_as)
    folders = [f for f in lim["folders"] if f not in ("/", HOME)]
    if not folders:
        raise Refused("attachments are off: your human has not set agent_draft_folders in "
                      "lockenv.cfg. Offer a link instead, or ask them to allow a folder.")
    home = None
    for f in folders:
        if under(real, f):
            home = f
            break
    if home is None:
        raise Refused("%s is outside the folders attachments may come from (%s)"
                      % (shown_as, ", ".join(folders)))
    rel = os.path.relpath(real, home)
    if any(part.startswith(".") for part in rel.split(os.sep)):
        raise Refused("%s is a hidden file or inside a hidden folder" % shown_as)


def check_attach(paths, lim):
    if paths is None:
        return []
    if not isinstance(paths, list) or any(not isinstance(p, str) for p in paths):
        raise Refused("attach is a list of file paths")
    if len(paths) > lim["agent_draft_max_files"]:
        raise Refused("%d attachments at most" % lim["agent_draft_max_files"])
    out, total, cap = [], 0, lim["agent_draft_max_mb"] * 1024 * 1024
    for p in paths:
        if not os.path.isabs(p) or "\x00" in p or "\n" in p:
            raise Refused("attachments need full paths (got %r)" % p)
        p = os.path.normpath(p)
        try:
            st = os.lstat(p)
        except OSError:
            raise Refused("%s does not exist" % p)
        if stat.S_ISLNK(st.st_mode):
            raise Refused("%s is a symlink. Attach the file itself." % p)
        if not stat.S_ISREG(st.st_mode):
            raise Refused("%s is not a regular file" % p)
        real = os.path.realpath(p)
        place_ok(real, lim, p)
        if real in [a["path"] for a in out]:
            raise Refused("%s is attached twice" % p)
        total += st.st_size
        if total > cap:
            raise Refused("%s takes the attachments over %d MB (%.1f MB in all). Send it as a "
                          "link instead." % (p, lim["agent_draft_max_mb"], total / 1048576.0))
        out.append({"path": real, "name": os.path.basename(real), "bytes": st.st_size})
    return out


def check(req, lim):
    if not isinstance(req, dict):
        raise Refused("a draft request is an object with purpose, to, subject and body")
    extra = set(req) - FIELDS
    if extra:
        raise Refused("unknown field %s (there is no send, and no bcc)" % ", ".join(sorted(extra)))
    purpose = check_text(req.get("purpose"), "--purpose", 12, 240)
    to = check_addresses(req.get("to"), "--to")
    cc = check_addresses(req.get("cc"), "--cc")
    if not to:
        raise Refused("--to is required: at least one full address")
    every = to + cc
    if len(set(every)) != len(every):
        raise Refused("an address is listed twice")
    if len(every) > lim["agent_draft_max_recipients"]:
        raise Refused("%d recipients at most (to and cc together)" % lim["agent_draft_max_recipients"])
    thread = req.get("reply_to_thread")
    if thread is not None:
        thread = str(thread).strip()
        if not THREAD.match(thread):
            raise Refused("--reply-to-thread takes a thread id from an approved ask")
    subject = req.get("subject")
    if thread is not None:
        if subject is not None:
            raise Refused("a reply keeps the thread's subject: leave out --subject")
    else:
        subject = check_text(subject, "--subject", 1, 200)
    body = check_text(req.get("body"), "the body", 1, lim["agent_draft_max_body"], lines=True)
    out = {"purpose": purpose, "to": to, "cc": cc, "body": body,
           "attach": check_attach(req.get("attach"), lim)}
    if thread is not None:
        out["reply_to_thread"] = thread
    else:
        out["subject"] = subject
    return out


def recent(path, seconds, now):
    """Lines 'EPOCH VALUE' from path newer than seconds ago."""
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


def stage(req, lim, shown, drafts, stagedir, now=None):
    """The desk's check: everything in check(), plus the thread was shown, the
    hourly cap, and each attachment copied into stagedir and hashed there."""
    now = int(now if now is not None else time.time())
    job = check(req, lim)
    if "reply_to_thread" in job and job["reply_to_thread"] not in recent(shown, SHOWN_DAYS * 86400, now):
        raise Refused("--reply-to-thread %s was never sent to you by an approved ask "
                      "(in the last %d days)" % (job["reply_to_thread"], SHOWN_DAYS))
    made = len(recent(drafts, 3600, now))
    if made >= lim["agent_drafts_per_hour"]:
        raise Refused("%d drafts in the last hour already: the limit is %d an hour"
                      % (made, lim["agent_drafts_per_hour"]))
    total, cap = 0, lim["agent_draft_max_mb"] * 1024 * 1024
    for n, a in enumerate(job["attach"]):
        fd = os.open(a["path"], os.O_RDONLY | os.O_NOFOLLOW)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise Refused("%s is not a regular file" % a["path"])
            try:
                import fcntl
                opened = fcntl.fcntl(fd, F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0].decode()
            except (OSError, ImportError, ValueError):
                opened = a["path"]
            place_ok(os.path.realpath(opened), lim, a["path"])
            folder = os.path.join(stagedir, str(n))
            os.mkdir(folder, 0o700)
            dest = os.path.join(folder, a["name"])
            h, size = hashlib.sha256(), 0
            with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600),
                           "wb") as out:
                while True:
                    chunk = os.read(fd, 1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    total += len(chunk)
                    if total > cap:
                        raise Refused("%s takes the attachments over %d MB. Send it as a link instead."
                                      % (a["path"], lim["agent_draft_max_mb"]))
                    h.update(chunk)
                    out.write(chunk)
        finally:
            os.close(fd)
        a.update({"staged": dest, "bytes": size, "sha256": h.hexdigest()})
    return job


# ---------------------------------------------------------------- telling the human

def size_text(n):
    if n >= 1048576:
        return "%.1f MB" % (n / 1048576.0)
    if n >= 1024:
        return "%.0f KB" % (n / 1024.0)
    return "%d bytes" % n


def describe(job):
    lines = ["Purpose:  " + job["purpose"],
             "To:       " + ", ".join(job["to"])]
    if job["cc"]:
        lines.append("Cc:       " + ", ".join(job["cc"]))
    if "reply_to_thread" in job:
        lines.append("Subject:  (a reply in thread %s, which keeps its subject)" % job["reply_to_thread"])
    else:
        lines.append("Subject:  " + job["subject"])
    lines += ["", "Body (%d characters, all of it):" % len(job["body"]),
              "-" * 60, job["body"].rstrip("\n"), "-" * 60]
    if job["attach"]:
        lines.append("Attachments (%d):" % len(job["attach"]))
        for a in job["attach"]:
            short = a.get("sha256", "")[:12] or "not yet hashed"
            lines.append("  %s  %s  sha256 %s\n      %s" % (a["name"], size_text(a["bytes"]), short, a["path"]))
    else:
        lines.append("Attachments: none")
    lines += ["", "This creates a draft. It does not send."]
    return "\n".join(lines)


def reason(job, code):
    s = "[%s] agent draft to %s" % (code, job["to"][0])
    if len(job["to"]) + len(job["cc"]) > 1:
        s += " +%d" % (len(job["to"]) + len(job["cc"]) - 1)
    s += ": " + (job.get("subject") or "reply in thread %s" % job["reply_to_thread"])
    if job["attach"]:
        s += ", %d file%s" % (len(job["attach"]), "" if len(job["attach"]) == 1 else "s")
    return s[:200]


def provider_args(job):
    """HEY arguments. --draft is always there; nothing here can send."""
    if "reply_to_thread" in job:
        out = ["reply", job["reply_to_thread"], "--draft", "--replace-recipients"]
    else:
        out = ["compose", "--draft", "--subject=" + job["subject"]]
    out.append("--to=" + ",".join(job["to"]))
    if job["cc"]:
        out.append("--cc=" + ",".join(job["cc"]))
    out.append("--message=" + job["body"])
    for a in job["attach"]:
        out.append("--attach=" + a["staged"])
    out.append("--json")
    return out


def result(job, hey_text):
    try:
        data = json.loads(hey_text)
    except ValueError:
        data = None
    d = data.get("data") if isinstance(data, dict) else None
    draft_id = d.get("id") if isinstance(d, dict) else None
    if not isinstance(draft_id, int) or isinstance(draft_id, bool):
        raise Refused("the mail service did not say which draft it made")
    return {"ok": True, "draft_id": str(draft_id), "where": "HEY drafts",
            "attachments": [{"name": a["name"], "bytes": a["bytes"], "sha256": a["sha256"]}
                            for a in job["attach"]]}


# ---------------------------------------------------------------- command line

def read_req():
    raw = sys.stdin.read(CEILING["agent_draft_max_body"] * 4 + 65537)
    try:
        return json.loads(raw)
    except ValueError:
        raise Refused("the request is not JSON")


def main(argv):
    if not argv:
        sys.stderr.write(__doc__ or "")
        return 2
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "from-args":
            json.dump(from_args(rest), sys.stdout)
        elif cmd == "check":
            json.dump(check(read_req(), limits_from(rest[0])), sys.stdout)
        elif cmd == "stage":
            json.dump(stage(read_req(), limits_from(rest[0]), rest[1], rest[2], rest[3]), sys.stdout)
        elif cmd == "describe":
            print(describe(json.load(sys.stdin)))
        elif cmd == "reason":
            print(reason(json.load(sys.stdin), rest[0]))
        elif cmd == "args":
            for a in provider_args(json.load(sys.stdin)):
                sys.stdout.write(a + "\0")
        elif cmd == "result":
            with open(rest[0]) as f:
                json.dump(result(json.load(sys.stdin), f.read()), sys.stdout)
        elif cmd == "setbody":
            job = json.load(sys.stdin)
            with open(rest[0], encoding="utf-8") as f:
                body = f.read()
            lim = limits_from(rest[1])
            job["body"] = check_text(body, "the body", 1, lim["agent_draft_max_body"], lines=True)
            json.dump(job, sys.stdout)
        else:
            sys.stderr.write("draft.py: unknown command %s\n" % cmd)
            return 2
    except Refused as e:
        json.dump({"ok": False, "refused": str(e)}, sys.stdout)
        sys.stdout.write("\n")
        return 2
    except OSError as e:
        json.dump({"ok": False, "refused": "a file could not be read: %s" % e.strerror}, sys.stdout)
        sys.stdout.write("\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
