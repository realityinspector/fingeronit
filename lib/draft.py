"""fingeronit drafts: the one shape an agent's draft request may take.

An agent may leave a draft in the human's HEY drafts. It never sends: there is
no send flag here, and the desk only ever runs the provider with --draft.

The agent side checks a request before queueing it. The desk checks it again
from scratch, copies each attachment into a private folder (so the bytes the
human approves are the bytes that are attached), and shows everything.

Usage (python3 -I draft.py CMD ...):
  from-args ARGS...                agent flags -> request JSON (reads --body-file)
  check CFG                        request JSON on stdin -> checked JSON, or refusal (exit 2)
  stage CFG SHOWN DRAFTS STAGEDIR [PROVIDER]  request JSON on stdin -> checked JSON with staged copies
  describe                         checked JSON on stdin -> what the human reads
  reason CODE                      checked JSON on stdin -> the Touch ID line
  args                             checked JSON on stdin -> provider arguments, one per line
  result HEYJSON                   checked JSON on stdin -> the JSON the agent gets
  setbody FILE CFG                 checked JSON on stdin -> same, with the body from FILE
  outside                          checked JSON on stdin -> folders the human has not allowed yet
  allow CFG FOLDER...              add folders to agent_draft_folders in CFG
  issued FILE DRAFTID              checked JSON on stdin -> remember a draft this tool saved (30 days)
  sent-from-args ARGS...           fingeronit sent flags -> request JSON
  sent-check                       request JSON on stdin -> checked JSON, or refusal (exit 2)
  sent-stage CFG ISSUED CHECKS     the desk's check: this tool saved it, and the hourly cap
  sent-describe | sent-reason CODE | sent-search-args   for the human and the provider
  sent-listed DRAFTLIST            job on stdin -> present, absent or unreadable
  sent-candidates SEARCHJSON       job on stdin -> thread ids worth reading
  sent-answer DRAFTLIST THREAD...  job on stdin -> the JSON the agent gets (a state and a time)

CFG may be followed by the provider (hey or gmail) wherever it appears; the size
cap is that provider's own limit.
"""
import hashlib
import json
import os
import re
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from job import ADDRESS, Refused, cfg_lines, local_of  # noqa: E402

CEILING = {"agent_draft_max_recipients": 20, "agent_draft_max_body": 100000,
           "agent_draft_max_files": 20, "agent_drafts_per_hour": 20}
DEFAULTS = {"agent_draft_max_recipients": 10, "agent_draft_max_body": 20000,
            "agent_draft_max_files": 10, "agent_drafts_per_hour": 12,
            "agent_draft_max_mb": None}
# The size cap is the mail service's own limit, not ours. None: no published limit.
#   Gmail: 25 MB per message, all files together (support.google.com/mail/answer/6584).
#   HEY: publishes none; big files go out as download links (hey.com/features/big-files).
# agent_draft_max_mb in lockenv.cfg can only lower it.
PROVIDER_MB = {"hey": None, "gmail": 25}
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


def limits_from(cfg_path, provider=None):
    out: dict = dict(DEFAULTS)
    out["folders"] = []
    out["agent_draft_max_mb"] = PROVIDER_MB.get(provider or "")
    own_mb = None
    for line in cfg_lines(cfg_path):
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not sep:
            continue
        if key in CEILING and val.isdigit():
            out[key] = max(1, min(int(val), CEILING[key]))
        elif key == "agent_draft_max_mb" and val.isdigit() and int(val) > 0:
            own_mb = int(val)
        elif key == "agent_draft_folders":
            # Folders add up across lockenv.cfg and lockenv.local.cfg.
            for p in val.split(":"):
                p = os.path.realpath(os.path.expanduser(p.strip())) if p.strip() else ""
                if p and p not in out["folders"]:
                    out["folders"].append(p)
    if own_mb is not None:
        cap = out["agent_draft_max_mb"]
        out["agent_draft_max_mb"] = own_mb if cap is None else min(own_mb, cap)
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


def allowable(folder):
    """A folder the human may allow for good: not /, not home itself, not a denied place."""
    folder = os.path.realpath(folder)
    if folder in ("/", HOME, os.path.realpath(HOME)) or not under(folder, os.path.realpath(HOME)):
        return False
    return not any(under(folder, os.path.realpath(d)) or under(d, folder) for d in DENIED)


def place_ok(real, lim, shown_as):
    """real is a resolved path. Refuse never-attached places. Returns None when the
    file sits in an allowed folder, or else the folder the human must allow."""
    for d in DENIED:
        if under(real, os.path.realpath(d)) or under(real, d):
            raise Refused("%s is in a place that is never attached" % shown_as)
    if any(real.startswith(p) for p in DENIED_PREFIX):
        raise Refused("%s is in a place that is never attached" % shown_as)
    folders = [f for f in lim["folders"] if f not in ("/", HOME)]
    for f in folders:
        if under(real, f):
            rel = os.path.relpath(real, f)
            if any(part.startswith(".") for part in rel.split(os.sep)):
                raise Refused("%s is a hidden file or inside a hidden folder" % shown_as)
            return None
    # Not in an allowed folder: the desk asks the human. Only files in the home
    # folder, never hidden, never at the top of home.
    home = os.path.realpath(HOME)
    if not under(real, home):
        raise Refused("%s is outside your human's home folder, so it is never attached" % shown_as)
    rel = os.path.relpath(real, home)
    if any(part.startswith(".") for part in rel.split(os.sep)):
        raise Refused("%s is a hidden file or inside a hidden folder" % shown_as)
    return os.path.dirname(real)


def check_attach(paths, lim):
    if paths is None:
        return []
    if not isinstance(paths, list) or any(not isinstance(p, str) for p in paths):
        raise Refused("attach is a list of file paths")
    if len(paths) > lim["agent_draft_max_files"]:
        raise Refused("%d attachments at most" % lim["agent_draft_max_files"])
    mb = lim["agent_draft_max_mb"]
    out, total, cap = [], 0, (mb * 1024 * 1024 if mb is not None else None)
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
        ask = place_ok(real, lim, p)
        if real in [a["path"] for a in out]:
            raise Refused("%s is attached twice" % p)
        total += st.st_size
        if cap is not None and total > cap:
            raise Refused("%s takes the attachments over the mail service's %d MB limit "
                          "(%.1f MB in all). Send it as a link instead." % (p, mb, total / 1048576.0))
        item = {"path": real, "name": os.path.basename(real), "bytes": st.st_size}
        if ask:
            item["ask_folder"] = ask
        out.append(item)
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
           "attach": check_attach(req.get("attach"), lim),
           # What the agent proposed, so the answer can say whether the human changed it.
           # The first is of the text exactly as sent (what sha256sum gives on the file);
           # the second is of the checked text the desk compares against.
           "body_requested_sha256": hashlib.sha256(req["body"].encode("utf-8")).hexdigest(),
           "body_checked_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}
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
    mb = lim["agent_draft_max_mb"]
    total, cap = 0, (mb * 1024 * 1024 if mb is not None else None)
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
            ask = place_ok(os.path.realpath(opened), lim, a["path"])
            if ask:
                a["ask_folder"] = ask
            else:
                a.pop("ask_folder", None)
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
                    if cap is not None and total > cap:
                        raise Refused("%s takes the attachments over the mail service's %d MB "
                                      "limit. Send it as a link instead." % (a["path"], mb))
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
        asks = outside(job)
        if asks:
            lines += ["", "Not in a folder you have allowed for attachments yet:"]
            lines += ["  " + f for f in asks]
            lines.append("You can allow it for this draft only, or for good.")
    else:
        lines.append("Attachments: none")
    lines += ["", "This creates a draft. It does not send."]
    return "\n".join(lines)


def reason(job, code, lazy=False):
    if lazy:
        return lazy_reason(job, code)
    s = "[%s] agent draft to %s" % (code, job["to"][0])
    if len(job["to"]) + len(job["cc"]) > 1:
        s += " +%d" % (len(job["to"]) + len(job["cc"]) - 1)
    s += ": " + (job.get("subject") or "reply in thread %s" % job["reply_to_thread"])
    if job["attach"]:
        s += ", %d file%s" % (len(job["attach"]), "" if len(job["attach"]) == 1 else "s")
    return s[:200]


def lazy_reason(job, code):
    """The Touch ID prompt in lazy-trusted mode, where it is the whole review."""
    n = len(job["to"]) + len(job["cc"])
    s = "[%s] Save agent draft (not sent) to %s" % (code, job["to"][0])
    if n > 1:
        s += " +%d" % (n - 1)
    s += ": " + (job.get("subject") or "reply in thread %s" % job["reply_to_thread"])
    if job["attach"]:
        s += ", %d file%s" % (len(job["attach"]), "" if len(job["attach"]) == 1 else "s")
        if outside(job):
            s += " (from a folder not yet allowed)"
    return s[:200]


def outside(job):
    seen = []
    for a in job.get("attach", []):
        f = a.get("ask_folder")
        if f and f not in seen:
            seen.append(f)
    return seen


def allow(cfg_path, folders):
    """Add folders to agent_draft_folders in lockenv.local.cfg (your own settings,
    not in git). The desk calls this only after the human chose to allow them for
    good, and the draft was saved with Touch ID."""
    cfg_path = local_of(cfg_path)
    if not os.path.exists(cfg_path):
        fd = os.open(cfg_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, LOCAL_HEAD.encode())
        os.close(fd)
    keep = []
    for f in folders:
        f = os.path.realpath(f)
        if not allowable(f) or ":" in f or "\n" in f:
            raise Refused("%s cannot be allowed for good" % f)
        keep.append(f)
    with open(cfg_path) as fh:
        lines = fh.read().split("\n")
    found = False
    for i, line in enumerate(lines):
        key, sep, val = line.partition("=")
        if sep and key.strip() == "agent_draft_folders":
            have = [p.strip() for p in val.split(":") if p.strip()]
            real = [os.path.realpath(os.path.expanduser(p)) for p in have]
            have += [f for f in keep if f not in real]
            lines[i] = "agent_draft_folders = " + ":".join(have)
            found = True
    if not found:
        lines.insert(len(lines) - 1 if lines and lines[-1] == "" else len(lines),
                     "agent_draft_folders = " + ":".join(keep))
    tmp = cfg_path + ".new"
    with open(tmp, "w") as fh:
        fh.write("\n".join(lines))
    os.chmod(tmp, 0o600)
    os.replace(tmp, cfg_path)


LOCAL_HEAD = ("# Your own fingeronit settings. Not in git. Read after lockenv.cfg, so a line\n"
              "# here wins. The desk's \"a\" and fingeronit nl write here.\n")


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
    out = {"ok": True, "draft_id": str(draft_id), "where": "HEY drafts",
           "attachments": [{"name": a["name"], "bytes": a["bytes"], "sha256": a["sha256"]}
                           for a in job["attach"]]}
    # Yes or no, and the hash of the agent's own text. Never the saved text or its hash:
    # a hash of what your human typed lets an agent test guesses at it.
    if "body_requested_sha256" in job:
        saved = hashlib.sha256(job["body"].encode("utf-8")).hexdigest()
        out["body_edited"] = saved != job.get("body_checked_sha256")
        out["body_requested_sha256"] = job["body_requested_sha256"]
    return out


# ---------------------------------------------------------------- was it sent?
#
# An agent may ask, once your human approves it with Touch ID, whether a draft
# THIS TOOL SAVED was later sent. It learns one word and a time, never content.
#
# What HEY can tell us, and how far it is trusted:
#   - A draft still in `draft list --all` is certainly still a draft.
#   - A draft that has left the list was sent, discarded, or edited into a new
#     draft id. HEY does not say which. So "gone" alone is never "sent".
#   - "sent" needs a message as well: one in the thread (a reply's thread, or a
#     thread whose subject is the draft's subject and that was sent to the draft's
#     To address) created after the draft was saved, addressed to every To
#     address the draft had. Only then is it "sent", with that message's time.
#   - Anything else is "unknown". "deleted" is never claimed: HEY gives no
#     signal that tells a discarded draft from one sent somewhere fingeronit
#     cannot see.
# The answer is read from HEY's JSON by lib/thread.py's own field names
# (recipients.to[].email_address, created_at); if HEY changes them the answer
# becomes "unknown", never a guess.

ISSUED_DAYS = 30
SENT_STATES = ("sent", "still_draft", "unknown")
DRAFT_ID = re.compile(r"^[0-9]{1,20}$")
SENT_CEILING = {"agent_sent_checks_per_hour": 60}
SENT_DEFAULTS = {"agent_sent_checks_per_hour": 20}


def sent_limits(cfg_path):
    out = dict(SENT_DEFAULTS)
    for line in cfg_lines(cfg_path):
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if sep and key in SENT_CEILING and val.isdigit():
            out[key] = max(1, min(int(val), SENT_CEILING[key]))
    return out


def sent_from_args(argv):
    req, i = {}, 0
    while i < len(argv):
        a = argv[i]
        if a == "--draft-id":
            if "draft_id" in req:
                raise Refused("give --draft-id once")
            if i + 1 >= len(argv):
                raise Refused("--draft-id needs a value")
            i += 1
            req["draft_id"] = argv[i]
        else:
            raise Refused("unknown flag %r (fingeronit sent --help lists them)" % a)
        i += 1
    return req


def sent_check(req):
    """The agent side's check: the shape only. The desk also checks that this tool saved the draft."""
    if not isinstance(req, dict):
        raise Refused("a sent request is an object with draft_id")
    extra = set(req) - {"draft_id"}
    if extra:
        raise Refused("unknown field %s (a sent request names only draft_id)" % ", ".join(sorted(extra)))
    did = req.get("draft_id")
    if isinstance(did, int) and not isinstance(did, bool):
        did = str(did)
    if not isinstance(did, str) or not DRAFT_ID.match(did.strip()):
        raise Refused("--draft-id takes the draft id fingeronit draft gave you (digits)")
    return {"draft_id": did.strip()}


def issued_note(path, job, draft_id, now=None):
    """Remember a draft this tool saved: enough to ask HEY about it later, kept
    ISSUED_DAYS days like the thread ids an ask returned."""
    rec = {"t": int(now if now is not None else time.time()), "draft_id": str(draft_id), "to": job["to"]}
    if "reply_to_thread" in job:
        rec["thread"] = job["reply_to_thread"]
    else:
        rec["subject"] = job["subject"]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(rec) + "\n")


def issued_find(path, draft_id, now):
    found = None
    try:
        with open(path) as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(rec, dict) and rec.get("draft_id") == draft_id
                        and isinstance(rec.get("t"), int) and now - rec["t"] < ISSUED_DAYS * 86400):
                    found = rec
    except OSError:
        pass
    return found


def sent_stage(req, lim, issued_path, checks_path, now=None):
    """The desk's check: the shape, that this tool saved the draft in the last 30
    days, and the hourly cap on these checks."""
    now = int(now if now is not None else time.time())
    did = sent_check(req)["draft_id"]
    rec = issued_find(issued_path, did, now)
    if rec is None:
        raise Refused("draft %s was not left by an approved fingeronit draft in the last %d days"
                      % (did, ISSUED_DAYS))
    made = len(recent(checks_path, 3600, now))
    if made >= lim["agent_sent_checks_per_hour"]:
        raise Refused("%d sent checks in the last hour already: the limit is %d an hour"
                      % (made, lim["agent_sent_checks_per_hour"]))
    job = {"draft_id": did, "to": list(rec["to"]), "drafted_at": rec["t"]}
    for key in ("subject", "thread"):
        if key in rec:
            job[key] = rec[key]
    return job


def sent_describe(job):
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(job["drafted_at"]))
    what = ("a reply in thread %s" % job["thread"]) if "thread" in job else '"%s"' % job["subject"]
    return "\n".join([
        "Draft:    %s, to %s, %s" % (job["draft_id"], ", ".join(job["to"]), what),
        "Saved:    %s" % when,
        "",
        "It will learn only whether that draft was sent (and when), is still a draft,",
        "or cannot be told. It reads no mail text. This opens your login once, to look",
        "at your drafts and at the one thread the draft belongs to."])


def sent_reason(job, code, lazy=False):
    if lazy:
        return "[%s] Tell agent whether draft %s was sent" % (code, job["draft_id"])
    return "[%s] agent asks: was draft %s sent?" % (code, job["draft_id"])


def drafts_present(job, listing):
    """present, absent, or unreadable, from `draft list --all --json`."""
    try:
        data = json.loads(listing)
    except ValueError:
        return "unreadable"
    if not isinstance(data, dict) or data.get("ok") is False:
        return "unreadable"
    rows = data.get("data")
    if not isinstance(rows, list):
        return "unreadable"
    ids = [str(r.get("id")) for r in rows if isinstance(r, dict)]
    return "present" if job["draft_id"] in ids else "absent"


def sent_search_args(job, now=None):
    """The one search that finds the thread a new draft's send would be in: its
    subject, to its first To address, in the window since it was saved."""
    from job import bucket
    now = int(now if now is not None else time.time())
    days = max(1, -(-(now - job["drafted_at"]) // 86400))
    out = [job["subject"], "--to", job["to"][0]]
    b = bucket(days)
    if b:
        out += ["--date", b]
    return out


def sent_candidates(job, search_text, cap=3):
    """Thread ids from that search whose subject is the draft's own."""
    from job import blobs_of
    want = " ".join(job["subject"].lower().split())
    ids = []
    for blob in blobs_of(search_text):
        data = blob.get("data") if isinstance(blob, dict) else None
        for row in data if isinstance(data, list) else []:
            if not isinstance(row, dict):
                continue
            subj = " ".join(str(row.get("subject") or "").lower().split())
            tid = str(row.get("topic_id") or "")
            if subj == want and re.match(r"^[A-Za-z0-9_-]{1,64}$", tid) and tid not in ids:
                ids.append(tid)
    return ids[:cap]


def sent_evidence(job, thread_texts):
    """The earliest message in these threads sent to every To address after the
    draft was saved, as a UTC time; None if there is none."""
    from job import blobs_of, stamp_of
    from datetime import datetime, timezone
    want = set(a.lower() for a in job["to"])
    best = None
    for text in thread_texts:
        for blob in blobs_of(text):
            rows = blob.get("data") if isinstance(blob, dict) else None
            for m in rows if isinstance(rows, list) else []:
                if not isinstance(m, dict) or m.get("kind", "message") != "message":
                    continue
                when = stamp_of(m.get("created_at"))
                rec = m.get("recipients")
                to = rec.get("to") if isinstance(rec, dict) else None
                if when is None or not isinstance(to, list):
                    continue
                if when.timestamp() < job["drafted_at"] - 60:
                    continue
                got = set(str(r.get("email_address") or "").lower() for r in to if isinstance(r, dict))
                if want <= got and (best is None or when < best):
                    best = when
    return best.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if best else None


def sent_answer(job, listing, thread_texts):
    """The JSON the agent gets. Only a state and a time."""
    out = {"ok": True, "draft_id": job["draft_id"], "state": "unknown", "sent_at": None}
    seen = drafts_present(job, listing)
    if seen == "present":
        out["state"] = "still_draft"
        out["note"] = "The draft is still in your human's HEY drafts."
    elif seen == "absent":
        at = sent_evidence(job, thread_texts)
        if at:
            out.update(state="sent", sent_at=at, note="A message to the draft's recipients was sent after it was saved.")
        else:
            out["note"] = ("The draft is no longer in HEY drafts and no sent message could be found for it: "
                           "it may have been sent or discarded. Ask your human.")
    else:
        out["note"] = "HEY's drafts could not be read. Ask again later."
    return out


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
            json.dump(check(read_req(), limits_from(rest[0], rest[1] if len(rest) > 1 else None)), sys.stdout)
        elif cmd == "stage":
            lim = limits_from(rest[0], rest[4] if len(rest) > 4 else None)
            json.dump(stage(read_req(), lim, rest[1], rest[2], rest[3]), sys.stdout)
        elif cmd == "outside":
            for f in outside(json.load(sys.stdin)):
                print(f)
        elif cmd == "allow":
            allow(rest[0], rest[1:])
        elif cmd == "describe":
            print(describe(json.load(sys.stdin)))
        elif cmd == "reason":
            print(reason(json.load(sys.stdin), rest[0], rest[1:2] == ["lazy"]))
        elif cmd == "args":
            for a in provider_args(json.load(sys.stdin)):
                sys.stdout.write(a + "\0")
        elif cmd == "result":
            with open(rest[0]) as f:
                json.dump(result(json.load(sys.stdin), f.read()), sys.stdout)
        elif cmd == "sent-from-args":
            json.dump(sent_from_args(rest), sys.stdout)
        elif cmd == "sent-check":
            json.dump(sent_check(read_req()), sys.stdout)
        elif cmd == "sent-stage":  # CFG ISSUED CHECKS
            json.dump(sent_stage(read_req(), sent_limits(rest[0]), rest[1], rest[2]), sys.stdout)
        elif cmd == "sent-describe":
            print(sent_describe(json.load(sys.stdin)))
        elif cmd == "sent-reason":
            print(sent_reason(json.load(sys.stdin), rest[0], rest[1:2] == ["lazy"]))
        elif cmd == "sent-search-args":
            for a in sent_search_args(json.load(sys.stdin)):
                sys.stdout.write(a + "\0")
        elif cmd == "sent-listed":  # DRAFTLIST
            with open(rest[0]) as f:
                print(drafts_present(json.load(sys.stdin), f.read()))
        elif cmd == "sent-candidates":  # SEARCHJSON
            with open(rest[0]) as f:
                for tid in sent_candidates(json.load(sys.stdin), f.read()):
                    print(tid)
        elif cmd == "sent-answer":  # DRAFTLIST THREADJSON...
            texts = []
            for p in rest[1:]:
                with open(p) as f:
                    texts.append(f.read())
            with open(rest[0]) as f:
                json.dump(sent_answer(json.load(sys.stdin), f.read(), texts), sys.stdout)
        elif cmd == "sent-show":  # the answer JSON on stdin -> what the human reads
            ans = json.load(sys.stdin)
            print("  draft %s: %s%s\n  %s" % (ans["draft_id"], ans["state"],
                                              ", sent_at %s" % ans["sent_at"] if ans.get("sent_at") else "",
                                              ans.get("note", "")))
        elif cmd == "issued":  # FILE DRAFTID, job on stdin
            issued_note(rest[0], json.load(sys.stdin), rest[1])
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
