"""fingeronit jobs: the one shape an agent's mail request may take.

An agent never names a provider command. It asks for lookups, and each lookup
is narrow by construction: one person (a full address), words about the topic,
a time window, and a small number of threads. A whole request also carries a
purpose the human reads before approving it with Touch ID.

This file checks that shape, explains it to the human, turns it into provider
arguments, keeps only threads that really match, and trims what goes back.
The desk checks every request again before it shows it, so nothing an agent
sends can skip these rules.

Usage (python3 -I job.py CMD ...):
  from-args ARGS...          agent flags -> request JSON
  check CFG                  request JSON on stdin -> checked JSON, or refusal (exit 2)
  describe CFG               checked JSON on stdin -> what the human reads
  reason CODE                checked JSON on stdin -> the Touch ID line
  count                      checked JSON on stdin -> number of lookups
  clean                      checked JSON on stdin -> 1 for clean text (the default), 0 for --full
  want I                     checked JSON on stdin -> list or read, for lookup I
  args PROVIDER I            checked JSON on stdin -> search arguments, one per line
  max I                      checked JSON on stdin -> --max of lookup I
  pick JOBFILE I [candidates]
                             search JSON on stdin -> rows (id, date, from, subject);
                             candidates: the desk's longer list, screened next by
                             lib/private.py
  answer JOBFILE DIR CFG     -> the JSON the agent gets
  review                     answer JSON on stdin -> what the human checks before sending
  human-args ARGS...         fingeronit find flags -> request JSON (your human only, in Terminal)
  human-check                request JSON on stdin -> checked find job, or refusal (exit 2)

A find job is your human's own lookup, run from their Terminal with Touch ID.
It may name a sender by address, domain or name ("hyatt"), and needs no topic
words. The desk never accepts one: it checks every agent request with check.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

# Code ceilings. lockenv.cfg can only lower them.
CEILING = {"agent_max_days": 365, "agent_max_threads": 10,
           "agent_max_lookups": 5, "agent_max_chars": 200000}
DEFAULTS = {"agent_max_days": 90, "agent_max_threads": 5,
            "agent_max_lookups": 3, "agent_max_chars": 60000}
DEFAULT_MAX = 3
# Your human's own finds (fingeronit find / nl), never an agent's.
HUMAN = {"days": 3650, "max": 25, "lookups": 3, "chars": 200000}
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,24}$")
NAME = re.compile(r"^[^\W_][\w.'&+-]{0,38}[^\W_]$", re.UNICODE)
DEFAULT_CHARS = 20000
MIN_CHARS = 1000
MAX_WORDS = 6

ADDRESS = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+$")
WORD = re.compile(r"^[^\W_]([\w.'&+-]{0,38}[^\W_])?$", re.UNICODE)

# Words that say nothing about a topic, or ask for everything.
WEAK = set("""
a an and are as at be but by for from has have i in is it its me my no not of
on or our so that the their them then there these they this to us was we were
what when where which who why will with you your
all any anything every everyone everything each entire whole
mail mails email emails message messages thread threads inbox inboxes
subject subjects sender senders contact contacts sent received
stuff things latest recent new old
""".split())

# A purpose that asks for everything is refused, whatever the lookups say.
# "All mail from one person" is fine: every lookup names one address or domain,
# and the window and thread cap still hold. Anyone, or the whole mailbox, is not.
BROAD = [
    re.compile(r"\b(from|to|by|with)\s+(anyone|everyone|anybody|everybody|all\s+senders)\b", re.I),
    re.compile(r"\b(everything|dump|export|back ?up|archive|scrape|crawl|harvest|bulk)\b", re.I),
    re.compile(r"\b(list|show|read|get|fetch)\b[^.]{0,20}\b(my|the)\s+(inbox|mailbox|mail|email)\b", re.I),
    re.compile(r"\bever\b", re.I),
]


class Refused(Exception):
    pass


def local_of(cfg_path):
    """lockenv.local.cfg beside lockenv.cfg: your own settings, not in git."""
    base, ext = os.path.splitext(cfg_path)
    return base + ".local" + (ext or ".cfg")


def cfg_lines(cfg_path):
    """The lines of lockenv.cfg, then of lockenv.local.cfg, so a local line wins."""
    for path in (cfg_path, local_of(cfg_path)):
        try:
            with open(path) as f:
                for line in f:
                    yield line
        except OSError:
            pass


def limits_from(cfg_path):
    out = dict(DEFAULTS)
    for line in cfg_lines(cfg_path):
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if sep and key in CEILING and val.isdigit():
            out[key] = max(1, min(int(val), CEILING[key]))
    return out


# ---------------------------------------------------------------- parsing

def from_args(argv):
    """The flag form of a request. --then starts the next lookup."""
    req = {"purpose": None, "lookups": []}
    cur = {}
    i = 0

    def value(flag):
        nonlocal i
        if i + 1 >= len(argv):
            raise Refused("%s needs a value" % flag)
        i += 1
        return argv[i]

    while i < len(argv):
        a = argv[i]
        if a == "--purpose":
            if req["purpose"] is not None:
                raise Refused("give --purpose once")
            req["purpose"] = value(a)
        elif a == "--chars":
            if "chars" in req:
                raise Refused("give --chars once: it is for the whole request")
            req["chars"] = value(a)
        elif a in ("--clean", "--full"):
            if req.get("clean") is not None:
                raise Refused("give --clean or --full once")
            req["clean"] = a == "--clean"
        elif a in ("--newest", "--oldest"):
            cur["keep"] = a[2:]
        elif a in ("--from", "--to"):
            key = a[2:]
            if key in cur:
                raise Refused("one %s per lookup (use --then for another lookup)" % a)
            cur[key] = value(a)
        elif a == "--about":
            cur.setdefault("about", []).extend(value(a).split())
        elif a == "--days":
            cur["days"] = value(a)
        elif a == "--max":
            cur["max"] = value(a)
        elif a == "--read":
            cur["want"] = "read"
        elif a == "--list":
            cur["want"] = "list"
        elif a == "--then":
            req["lookups"].append(cur)
            cur = {}
        else:
            raise Refused("unknown flag %r (fingeronit ask --help lists them)" % a)
        i += 1
    req["lookups"].append(cur)
    return req


def _int(v, name):
    if isinstance(v, bool):
        raise Refused("%s must be a whole number" % name)
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    raise Refused("%s must be a whole number" % name)


def check_purpose(p):
    if not isinstance(p, str):
        raise Refused("say why, in --purpose: one sentence the human reads before approving")
    p = " ".join(p.split())
    if len(p) < 12:
        raise Refused("--purpose is too short: say what you need and why, in one sentence")
    if len(p) > 240:
        raise Refused("--purpose is too long: one sentence, 240 characters at most")
    if any(not ch.isprintable() for ch in p):
        raise Refused("--purpose must be plain text")
    for pat in BROAD:
        hit = pat.search(p)
        if hit:
            raise Refused("--purpose asks for too much (%r). Ask for one specific thing: "
                          "one person, one topic, a short time window" % hit.group(0))
    return p


def check_lookup(lk, n, lim):
    where = "lookup %d: " % n
    if not isinstance(lk, dict):
        raise Refused(where + "must be an object")
    extra = set(lk) - {"from", "to", "about", "days", "max", "want", "keep"}
    if extra:
        raise Refused(where + "unknown field %s" % ", ".join(sorted(extra)))
    have = [k for k in ("from", "to") if lk.get(k)]
    if len(have) != 1:
        raise Refused(where + "name exactly one person: --from ADDRESS (mail they sent) "
                      "or --to ADDRESS (mail sent to them)")
    direction = have[0]
    addr = lk[direction]
    if not isinstance(addr, str) or len(addr) > 254:
        raise Refused(where + "--%s must be one full email address, like name@example.com" % direction)
    addr = addr.strip().lower()
    match = "address"
    if not ADDRESS.match(addr):
        # A whole domain: mail from any address at it. Only --from, because the
        # desk checks each thread's senders, and it cannot check recipients.
        if direction == "from" and DOMAIN.match(addr.lstrip("@")):
            match, addr = "domain", addr.lstrip("@")
        elif direction == "from":
            raise Refused(where + "--from must be one full email address (name@example.com) "
                          "or one domain (example.com); no wildcards")
        else:
            raise Refused(where + "--to must be one full email address, like name@example.com "
                          "(a domain works only with --from)")

    # Topic words narrow a lookup; without them it is all mail from (or to) that
    # address or domain inside the window, up to the thread cap.
    about = lk.get("about")
    if about is None:
        about = []
    if isinstance(about, str):
        about = about.split()
    if not isinstance(about, list):
        raise Refused(where + "--about must be words")
    words = []
    for w in about:
        if not isinstance(w, str):
            raise Refused(where + "--about must be words")
        w = w.strip()
        low = w.lower()
        if not WORD.match(w) or len(w) < 3 or ":" in w:
            raise Refused(where + "%r is not a plain word of 3 to 40 letters or digits "
                          "(no search operators or symbols)" % w)
        if low in ("or", "and", "not", "around", "near"):
            raise Refused(where + "no search operators in --about")
        if low in WEAK:
            raise Refused(where + "%r says nothing about the topic. Use words the mail itself "
                          "would contain, like an order number or a product name" % w)
        if low not in [x.lower() for x in words]:
            words.append(w)
    if len(words) > MAX_WORDS:
        raise Refused(where + "--about takes %d words at most" % MAX_WORDS)

    if "days" not in lk:
        raise Refused(where + "--days N is required (1 to %d)" % lim["agent_max_days"])
    days = _int(lk["days"], "--days")
    if not 1 <= days <= lim["agent_max_days"]:
        raise Refused(where + "--days must be 1 to %d" % lim["agent_max_days"])

    cap = _int(lk.get("max", min(DEFAULT_MAX, lim["agent_max_threads"])), "--max")
    if not 1 <= cap <= lim["agent_max_threads"]:
        raise Refused(where + "--max must be 1 to %d threads" % lim["agent_max_threads"])

    want = lk.get("want", "list")
    if want not in ("list", "read"):
        raise Refused(where + "want is list (date, sender, subject) or read (also the text)")
    keep = lk.get("keep", "newest")
    if keep not in ("newest", "oldest"):
        raise Refused(where + "keep is newest (the end of each thread, the default) or oldest")
    out = {"dir": direction, "address": addr, "about": words,
           "days": days, "max": cap, "want": want, "keep": keep}
    if match == "domain":
        out["match"] = "domain"
    return out


def check(req, lim):
    if not isinstance(req, dict):
        raise Refused("a request is an object with purpose and lookups")
    extra = set(req) - {"purpose", "lookups", "chars", "clean"}
    if extra:
        raise Refused("unknown field %s" % ", ".join(sorted(extra)))
    purpose = check_purpose(req.get("purpose"))
    lookups = req.get("lookups")
    if not isinstance(lookups, list) or not lookups:
        raise Refused("ask for at least one lookup")
    if len(lookups) > lim["agent_max_lookups"]:
        raise Refused("%d lookups at most in one request" % lim["agent_max_lookups"])
    out = [check_lookup(lk, n, lim) for n, lk in enumerate(lookups, 1)]
    keys = [json.dumps(x, sort_keys=True) for x in out]
    if len(set(keys)) != len(keys):
        raise Refused("the same lookup twice")
    top = lim["agent_max_chars"]
    chars = _int(req.get("chars", min(DEFAULT_CHARS, top)), "--chars")
    if not MIN_CHARS <= chars <= top:
        raise Refused("--chars must be %d to %d (characters of text for the whole request)"
                      % (MIN_CHARS, top))
    clean = req.get("clean", True)  # clean is the default; --full keeps quoted copies
    if not isinstance(clean, bool):
        raise Refused("clean is true or false")
    return {"purpose": purpose, "lookups": out, "chars": chars, "clean": clean}


def human_lookup(lk, n):
    where = "lookup %d: " % n
    if not isinstance(lk, dict):
        raise Refused(where + "must be an object")
    extra = set(lk) - {"sender", "about", "days", "max", "want", "keep"}
    if extra:
        raise Refused(where + "unknown field %s" % ", ".join(sorted(extra)))
    sender = lk.get("sender") or ""
    if not isinstance(sender, str):
        raise Refused(where + "--sender is text")
    sender = sender.strip().lower()
    if not sender:
        match = "any"
    elif ADDRESS.match(sender):
        match = "address"
    elif DOMAIN.match(sender.lstrip("@")):
        match, sender = "domain", sender.lstrip("@")
    elif NAME.match(sender) and len(sender) >= 3 and sender not in WEAK:
        match = "name"
    else:
        raise Refused(where + "--sender is an address, a domain like hyatt.com, or one name like hyatt "
                      "(got %r)" % sender)
    about = lk.get("about") or []
    if isinstance(about, str):
        about = about.split()
    words = []
    for w in about:
        if not isinstance(w, str) or not WORD.match(w.strip()) or ":" in w:
            raise Refused(where + "%r is not a plain word" % w)
        w = w.strip()
        if w.lower() in ("or", "and", "not", "around", "near"):
            raise Refused(where + "no search operators in --about")
        if w.lower() not in [x.lower() for x in words] and w.lower() != sender:
            words.append(w)
    if len(words) > MAX_WORDS:
        raise Refused(where + "--about takes %d words at most" % MAX_WORDS)
    if match == "any" and not words:
        raise Refused(where + "name a sender (--sender) or some words (--about)")
    days = _int(lk.get("days", 365), "--days")
    if not 1 <= days <= HUMAN["days"]:
        raise Refused(where + "--days must be 1 to %d" % HUMAN["days"])
    want = lk.get("want", "list")
    if want not in ("list", "read"):
        raise Refused(where + "want is list or read")
    cap = _int(lk.get("max", 25 if want == "list" else 5), "--max")
    if not 1 <= cap <= HUMAN["max"]:
        raise Refused(where + "--max must be 1 to %d threads" % HUMAN["max"])
    keep = lk.get("keep", "newest")
    if keep not in ("newest", "oldest"):
        raise Refused(where + "keep is newest or oldest")
    return {"dir": "from", "address": sender, "match": match, "about": words,
            "days": days, "max": cap, "want": want, "keep": keep}


def human_check(req):
    if not isinstance(req, dict):
        raise Refused("a find is an object with lookups")
    extra = set(req) - {"purpose", "lookups", "chars", "clean"}
    if extra:
        raise Refused("unknown field %s" % ", ".join(sorted(extra)))
    purpose = req.get("purpose") or "your own search"
    if not isinstance(purpose, str) or any(not ch.isprintable() for ch in purpose):
        raise Refused("the purpose is plain text")
    lookups = req.get("lookups")
    if not isinstance(lookups, list) or not lookups:
        raise Refused("give at least one lookup")
    if len(lookups) > HUMAN["lookups"]:
        raise Refused("%d lookups at most" % HUMAN["lookups"])
    out = [human_lookup(lk, n) for n, lk in enumerate(lookups, 1)]
    chars = _int(req.get("chars", 40000), "--chars")
    if not MIN_CHARS <= chars <= HUMAN["chars"]:
        raise Refused("--chars must be %d to %d" % (MIN_CHARS, HUMAN["chars"]))
    clean = req.get("clean", True)
    if not isinstance(clean, bool):
        raise Refused("clean is true or false")
    return {"purpose": " ".join(purpose.split())[:240], "lookups": out, "chars": chars,
            "clean": clean, "human": True}


def human_args(argv):
    """fingeronit find flags. --then starts the next lookup."""
    req, cur, i = {"lookups": []}, {}, 0

    def value(flag):
        nonlocal i
        if i + 1 >= len(argv):
            raise Refused("%s needs a value" % flag)
        i += 1
        return argv[i]

    while i < len(argv):
        a = argv[i]
        if a in ("--sender", "--from"):
            cur["sender"] = value(a)
        elif a == "--about":
            cur.setdefault("about", []).extend(value(a).split())
        elif a in ("--days", "--max"):
            cur[a[2:]] = value(a)
        elif a == "--read":
            cur["want"] = "read"
        elif a in ("--newest", "--oldest"):
            cur["keep"] = a[2:]
        elif a == "--chars":
            req["chars"] = value(a)
        elif a == "--purpose":
            req["purpose"] = value(a)
        elif a == "--full":
            req["clean"] = False
        elif a == "--then":
            req["lookups"].append(cur)
            cur = {}
        else:
            raise Refused("unknown flag %r (fingeronit find --help lists them)" % a)
        i += 1
    req["lookups"].append(cur)
    return req


# ---------------------------------------------------------------- telling the human

def one_line(lk):
    match = lk.get("match", "address")
    if match == "any":
        who = "from anyone"
    elif match == "address":
        who = ("from " if lk["dir"] == "from" else "to ") + lk["address"]
    else:
        if match == "domain":
            who = 'from any address at %s' % lk["address"]
        else:
            who = 'from senders named or addressed "%s"' % lk["address"]
    if lk["want"] == "list":
        what = "date, sender, subject"
    else:
        what = "date, sender, subject, and text (%s part kept)" % lk.get("keep", "newest")
    about = ' about "%s"' % " ".join(lk["about"]) if lk["about"] else (", any topic" if match in ("address", "domain") else "")
    return 'mail %s%s, last %d days, up to %d thread%s: %s' % (
        who, about, lk["days"], lk["max"], "" if lk["max"] == 1 else "s", what)


def describe(job, lim):
    lines = ["Purpose:  " + job["purpose"]]
    for n, lk in enumerate(job["lookups"], 1):
        lines.append("  %d. %s" % (n, one_line(lk)))
    if any(lk["want"] == "read" for lk in job["lookups"]):
        lines.append("  Text: up to %d characters in all. A thread found twice is sent once."
                     " Attachments are separate (fingeronit attachments)." % job.get("chars", DEFAULT_CHARS))
        if job.get("clean", True):
            lines.append("  Clean: quoted history that repeats the thread, and HTML, are left out.")
        else:
            lines.append("  Full: every quoted copy and the raw text are kept (--full).")
    return "\n".join(lines)


def lazy_reason(job, code):
    """The Touch ID prompt in lazy-trusted mode: the only place the human reads what
    is about to go to the agent unreviewed. Structured fields only, never the
    agent's purpose text. Most important first: macOS shows 140 characters."""
    first = job["lookups"][0]
    match = first.get("match", "address")
    if match == "any":
        who = "from anyone"
    elif match == "domain":
        who = "from @" + first["address"]
    elif match == "address":
        who = first["dir"] + " " + first["address"]
    else:
        who = 'named "%s"' % first["address"]
    s = "[%s] Send agent now: %s" % (code, who)
    if first["about"]:
        s += " about " + " ".join(first["about"])
    s += ", %dd, %d %s" % (first["days"], first["max"], "with text" if first["want"] != "list" else "rows")
    if len(job["lookups"]) > 1:
        s += ", +%d lookup%s" % (len(job["lookups"]) - 1, "" if len(job["lookups"]) == 2 else "s")
    return s[:200]


def reason(job, code, lazy=False):
    if lazy and not job.get("human"):
        return lazy_reason(job, code)
    first = job["lookups"][0]
    if job.get("human"):
        s = "[%s] your find: %s" % (code, one_line(first))
        if len(job["lookups"]) > 1:
            s += ", +%d more" % (len(job["lookups"]) - 1)
        return s[:200]
    s = "[%s] agent lookup: %s %s%s about %s, %dd, %d max" % (
        code, first["dir"], "domain " if first.get("match") == "domain" else "",
        first["address"], " ".join(first["about"]) or "anything",
        first["days"], first["max"])
    if len(job["lookups"]) > 1:
        s += ", +%d more" % (len(job["lookups"]) - 1)
    return s[:200]


# ---------------------------------------------------------------- provider side

def bucket(days):
    if days <= 7:
        return "last_7_days"
    if days <= 30:
        return "last_30_days"
    if days <= 90:
        return "last_90_days"
    return None


def search_args(job, provider, i):
    lk = job["lookups"][i]
    match = lk.get("match", "address")
    if match != "address":
        # Your human's find: the sender's name goes into the search as a word,
        # and pick() checks each thread's senders really carry it.
        words = list(lk["about"])
        if match == "name":
            words.insert(0, lk["address"])
        out = []
        if provider == "gmail":
            for w in words:
                out += ["--word", w]
            if match == "domain":
                out += ["--from", lk["address"]]
        else:
            if match == "domain":
                words.insert(0, lk["address"].split(".")[-2])
            out = [" ".join(words)]
        b = bucket(lk["days"])
        if b:
            out += ["--date", b]
        return out + ["--all"]
    if provider == "gmail":
        out = []
        for w in lk["about"]:
            out += ["--word", w]
    else:
        out = [" ".join(lk["about"])]
    out += ["--" + lk["dir"], lk["address"]]
    b = bucket(lk["days"])
    if b:
        out += ["--date", b]
    return out


def blobs_of(text):
    dec = json.JSONDecoder()
    out, i, n = [], 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        try:
            obj, i = dec.raw_decode(text, i)
        except ValueError:
            break
        out.append(obj)
    return out


STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)(?:\.(\d+))?\s*(Z|[+-]\d{2}:?\d{2})?$")


def stamp_of(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
    if not isinstance(value, str):
        return None
    m = STAMP.match(value.strip())
    if not m:
        return None
    clock = m.group(2) if m.group(2).count(":") == 2 else m.group(2) + ":00"
    frac = (m.group(3) or "0")[:6].ljust(6, "0")
    tz = m.group(4) or "+00:00"
    if tz == "Z":
        tz = "+00:00"
    elif ":" not in tz:
        tz = tz[:3] + ":" + tz[3:]
    try:
        return datetime.fromisoformat("%sT%s.%s%s" % (m.group(1), clock, frac, tz))
    except ValueError:
        return None


def clean(value, cap=200):
    s = "".join(" " if (ch in "\t\r\n" or not ch.isprintable()) else ch for ch in str(value))
    return s[:cap]


THREAD_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def pick(job, i, text, now=None, candidates=False):
    """Threads from a search that really match the lookup, newest first.
    candidates: the desk's list to screen for private messages (lib/private.py),
    longer than --max because a private thread does not count; no MORE."""
    lk = job["lookups"][i]
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=lk["days"])
    rows = []

    def walk(obj):
        if isinstance(obj, list):
            for x in obj:
                walk(x)
        elif isinstance(obj, dict):
            if "topic_id" in obj:
                rows.append(obj)
            else:
                for key in ("data", "results", "matches"):
                    if key in obj:
                        walk(obj[key])

    for blob in blobs_of(text):
        walk(blob)
    keep, seen, fwd = [], set(), []
    for row in rows:
        tid = str(row.get("topic_id") or "")
        if not THREAD_ID.match(tid) or tid in seen:
            continue
        msgs = [m for m in (row.get("messages") or []) if isinstance(m, dict)]
        senders, names = [], []
        for m in msgs:
            c = m.get("creator")
            if isinstance(c, dict):
                senders.append(str(c.get("email_address") or "").strip().lower())
                names.append(str(c.get("name") or "").strip().lower())
        match = lk.get("match", "address")
        # The provider said it matched; fingeronit checks it did. For the desk, a
        # thread whose senders do not match may still forward a message that does:
        # it is tagged, and lib/private.py sends only such a forward from it.
        miss = (match == "address" and lk["dir"] == "from" and lk["address"] not in senders) or \
            (match == "domain" and not any(a.endswith("@" + lk["address"]) or a.endswith("." + lk["address"])
                                           for a in senders))
        if miss and not (candidates and match in ("address", "domain")):
            continue
        if match == "name" and not any(lk["address"] in x for x in senders + names):
            continue
        when = None
        for m in msgs:
            s = stamp_of(m.get("created_at"))
            if s and (when is None or s > when):
                when = s
        if when is None:
            when = stamp_of(row.get("updated_at")) or stamp_of(row.get("active_at"))
        if when is None or when < cutoff:
            continue
        seen.add(tid)
        # Mail headers are written by strangers: no control characters reach a terminal.
        sender = clean(next((s for s in reversed(senders) if s), ""), 254)
        if miss:
            fwd.append((when, tid, sender, clean(row.get("subject") or "(no subject)"), "fwd"))
            continue
        keep.append((when, tid, sender, clean(row.get("subject") or "(no subject)")))
    keep.sort(key=lambda r: r[0], reverse=True)
    fwd.sort(key=lambda r: r[0], reverse=True)
    if candidates:
        return keep[:lk["max"] * 3 + 1] + fwd[:lk["max"] + 1], False
    more = len(keep) > lk["max"]
    return keep[:lk["max"]], more


def answer(job, work, lim):
    out = {"ok": True, "purpose": job["purpose"], "lookups": []}
    reads, first, read_first = [], {}, {}
    for i, lk in enumerate(job["lookups"]):
        entry = {"asked": one_line(lk), "threads": [], "more_matched": False, "withheld_private": 0,
                 "released_forwards": 0}
        try:
            with open("%s/l%d.tsv" % (work, i)) as f:
                lines = f.read().splitlines()
        except OSError:
            lines = ["ERROR"]
        if lines and lines[0] == "ERROR":
            entry["error"] = "the mail service did not answer this lookup"
            lines = []
        for line in lines:
            if line == "MORE":
                entry["more_matched"] = True
                continue
            if line.startswith("WITHHELD\t"):
                # Messages only among your private participants: a count, nothing else.
                n = line.split("\t", 1)[1]
                entry["withheld_private"] = int(n) if n.isdigit() else 0
                continue
            if line.startswith("RELEASED\t"):
                n = line.split("\t", 1)[1]
                entry["released_forwards"] = int(n) if n.isdigit() else 0
                continue
            parts = line.split("\t")
            if len(parts) == 5 and parts[4] == "released":
                parts = parts[:4]
                released = True
            elif len(parts) == 4:
                released = False
            else:
                continue
            t = {"id": parts[0], "date": parts[1], "from": parts[2], "subject": parts[3]}
            if released:
                # A third-party message your human's private participant forwarded: sent alone.
                t["released_from_private_forward"] = True
            tid = parts[0]
            # A thread an earlier lookup already sent is pointed at, not sent twice.
            if lk["want"] == "read":
                if tid in read_first:
                    t["same_as_lookup"] = read_first[tid]
                else:
                    read_first[tid] = i + 1
                    reads.append((t, "%s/t%d_%s.md" % (work, i, tid), lk.get("keep", "newest")))
            elif tid in first:
                t["same_as_lookup"] = first[tid]
            first.setdefault(tid, i + 1)
            entry["threads"].append(t)
        out["lookups"].append(entry)
    if reads:
        top = HUMAN["chars"] if job.get("human") else lim["agent_max_chars"]
        budget = min(job.get("chars", DEFAULT_CHARS), top)
        each = max(200, budget // len(reads))
        for t, path, keep in reads:
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    body = f.read(4000000)
            except OSError:
                t["text"] = None
                t["error"] = "could not read this thread"
                continue
            t["text_length"] = len(body)
            if len(body) > each:
                if keep == "oldest":
                    body = body[:each] + "\n[cut here: %d later characters not sent]" % (len(body) - each)
                else:
                    body = "[%d earlier characters not sent]\n" % (len(body) - each) + body[-each:]
            t["text"] = body
    out["note"] = "Approved once, for this purpose only. Attachments are not included: ask for a thread's files with fingeronit attachments --thread ID."
    return out


def released_count(ans):
    return sum(1 for lk in ans.get("lookups", []) for t in lk.get("threads", [])
               if t.get("released_from_private_forward"))


def drop_released(ans):
    """The answer without its released forwards: your human chose not to send them."""
    out = json.loads(json.dumps(ans))
    for lk in out.get("lookups", []):
        lk["threads"] = [t for t in lk.get("threads", []) if not t.get("released_from_private_forward")]
        lk["released_forwards"] = 0
    return out


def review(ans):
    lines = []
    for n, lk in enumerate(ans.get("lookups", []), 1):
        lines.append("  %d. %s" % (n, lk.get("asked", "")))
        if lk.get("error"):
            lines.append("     (%s)" % lk["error"])
        if not lk.get("threads"):
            lines.append("     nothing matched")
        for t in lk.get("threads", []):
            size = ""
            if t.get("same_as_lookup"):
                size = "  (same thread as lookup %d, sent once)" % t["same_as_lookup"]
            elif t.get("text") is not None and "text" in t:
                size = "  (%d of %d characters of text)" % (len(t["text"]), t.get("text_length", 0))
            if t.get("released_from_private_forward"):
                size += "  (released from a private forward)"
            lines.append("     %s  %s  %s%s" % (t["date"], t["from"] or "?", t["subject"], size))
        if lk.get("more_matched"):
            lines.append("     (more matched; only these are sent)")
        if lk.get("withheld_private"):
            n = lk["withheld_private"]
            lines.append("     (%d private message%s withheld; the agent gets only the count)" % (n, "" if n == 1 else "s"))
        if lk.get("released_forwards"):
            n = lk["released_forwards"]
            lines.append("     (%d forwarded third-party message%s released from private mail, without the forwarder's note)"
                         % (n, "" if n == 1 else "s"))
    return "\n".join(lines)


# ---------------------------------------------------------------- command line

def main(argv):
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "from-args":
            json.dump(from_args(rest), sys.stdout)
            return 0
        if cmd == "human-args":
            json.dump(human_args(rest), sys.stdout)
            return 0
        if cmd == "human-check":
            try:
                req = json.loads(sys.stdin.read(65537))
            except ValueError:
                raise Refused("the request is not JSON")
            json.dump(human_check(req), sys.stdout)
            return 0
        if cmd == "check":
            lim = limits_from(rest[0])
            raw = sys.stdin.read(65537)
            if len(raw) > 65536:
                raise Refused("request too large")
            try:
                req = json.loads(raw)
            except ValueError:
                raise Refused("the request is not JSON")
            json.dump(check(req, lim), sys.stdout)
            return 0
        job = None
        if cmd in ("describe", "reason", "count", "args", "want", "max", "clean"):
            job = json.load(sys.stdin)
        if cmd == "describe":
            print(describe(job, limits_from(rest[0])))
        elif cmd == "reason":
            print(reason(job, rest[0], rest[1:2] == ["lazy"]))
        elif cmd == "clean":
            print(1 if job.get("clean", True) else 0)
        elif cmd == "count":
            print(len(job["lookups"]))
        elif cmd == "want":
            print(job["lookups"][int(rest[0])]["want"])
        elif cmd == "max":
            print(job["lookups"][int(rest[0])]["max"])
        elif cmd == "args":
            for a in search_args(job, rest[0], int(rest[1])):
                print(a)
        elif cmd == "pick":
            with open(rest[0]) as f:
                job = json.load(f)
            rows, more = pick(job, int(rest[1]), sys.stdin.read(), candidates="candidates" in rest[2:])
            for r in rows:
                when, tid, sender, subject = r[:4]
                sys.stdout.write("%s\t%s\t%s\t%s%s\n" % (
                    tid, when.astimezone().strftime("%Y-%m-%d %H:%M"), sender, subject,
                    "".join("\t" + x for x in r[4:])))
            if more:
                sys.stdout.write("MORE\n")
        elif cmd == "answer":
            with open(rest[0]) as f:
                job = json.load(f)
            json.dump(answer(job, rest[1], limits_from(rest[2])), sys.stdout, indent=1)
            sys.stdout.write("\n")
        elif cmd == "review":
            print(review(json.load(sys.stdin)))
        elif cmd == "released":
            print(released_count(json.load(sys.stdin)))
        elif cmd == "drop-released":
            json.dump(drop_released(json.load(sys.stdin)), sys.stdout, indent=1)
            sys.stdout.write("\n")
        else:
            sys.stderr.write("job.py: unknown command %s\n" % cmd)
            return 2
    except Refused as e:
        json.dump({"ok": False, "refused": str(e)}, sys.stdout)
        sys.stdout.write("\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
