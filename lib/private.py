"""fingeronit private participants: mail only among them never reaches an agent.

A message is private when every address in its From, To, Cc and Bcc is in one
private set (lockenv.cfg: private_participants, and any private_set.NAME). The
desk screens each message of each thread before anything is listed, counted
against the --chars budget, or sent: a private message is dropped, a thread left
with no messages is dropped whole, and a kept message that quotes a private one
loses that quote (clean text) or is withheld itself (--full). A message whose
headers are missing or cannot be read is withheld. Only your human configures
this; no agent flag or field can weaken it. With no private set at all, nothing
is sent: every message counts as private (fail closed) and the desk refuses
agent requests until your human names one. No address is built into the code.

A third-party message forwarded inside a private message is released on its
own (release_private_forwards, true unless your human sets it false): only a
forwarded block whose own From, To, Cc and Date read cleanly and name someone
outside the set, with its own headers and text, never the forwarder's note or
the wrapper's headers. It is matched against the lookup by its own headers,
words and date, and goes out as its own item, "fwd-THREAD-N".

Usage (python3 -I private.py CMD ...):
  judge CFG JOBFILE I THREADJSON MDFILE   candidate row on stdin -> one judged line
  rows JOBFILE I                          judged lines on stdin -> lookup rows for job.py answer
  note JOBFILE WORK                       -> what your human alone reads about withheld mail
  attachments CFG THREADJSON LISTJSON OUT -> attachment ids of kept messages into OUT,
                                             the number withheld on stdout; exit 3 if
                                             every message in the thread is private
  strip CFG FILE                          thread JSON -> the same JSON without private messages
  doctor CFG                              -> "ok|warn|bad<TAB>line" for fingeronit doctor
  ready CFG                               exit 0 when a private set is configured, else 1
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job as J  # noqa: E402
import thread as T  # noqa: E402

ADDR = re.compile(r"^[a-z0-9._%+'-]{1,64}@[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$")
EMAILS = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
GMAIL = ("gmail.com", "googlemail.com")
NOTE = "[quoted message removed]"
NO_SUBJECT = "(no subject shown)"


# ---------------------------------------------------------------- addresses

def norm_addr(s):
    """lower case, no display name or angle brackets; Gmail ignores dots and +tags."""
    if not isinstance(s, str):
        return None
    s = s.strip()
    m = re.search(r"<([^<>]*)>\s*$", s)
    if m:
        s = m.group(1)
    s = s.strip().strip("\"'").strip().lower()
    if not ADDR.match(s):
        return None
    local, dom = s.rsplit("@", 1)
    if dom in GMAIL:
        local, dom = local.split("+", 1)[0].replace(".", ""), "gmail.com"
        if not local:
            return None
    return local + "@" + dom


def digest(addr):
    return hashlib.sha256(addr.encode()).hexdigest()


class Private:
    def __init__(self):
        self.sets = []        # (name, frozenset of digests, [addresses])
        self.missing = False  # no set configured: everything is withheld
        self.warnings = []
        self.release = True   # release_private_forwards

    def owner(self, addrs):
        """The set holding every one of addrs, or None."""
        ds = {digest(a) for a in addrs}
        for name, s, _ in self.sets:
            if ds <= s:
                return name
        return None

    def member(self, addr):
        d = digest(addr)
        return any(d in s for _, s, _ in self.sets)


def _addrs(val, where, warnings):
    out = []
    for part in re.split(r"[,\s]+", val.split(" #", 1)[0]):
        if not part:
            continue
        a = norm_addr(part)
        if a is None:
            warnings.append("%s: %r is not an address; it was ignored" % (where, part))
        elif a not in out:
            out.append(a)
    return out


def load(cfg_path):
    """The private sets from lockenv.cfg and lockenv.local.cfg (a local line wins)."""
    p = Private()
    main, named = None, {}
    for line in J.cfg_lines(cfg_path):
        key, sep, val = line.partition("=")
        key = key.strip()
        if not sep:
            continue
        if key == "private_participants":
            main = val.strip()
        elif key == "release_private_forwards":
            v = val.split(" #", 1)[0].strip().lower()
            if v in ("true", "yes", "1", "on"):
                p.release = True
            elif v in ("false", "no", "0", "off"):
                p.release = False
            else:
                p.release = False
                p.warnings.append("release_private_forwards = %r is not true or false; forwards stay withheld" % v)
        elif key.startswith("private_set."):
            name = key[len("private_set."):].strip()
            if re.match(r"^[A-Za-z0-9_-]{1,32}$", name):
                named[name] = val.strip()
            else:
                p.warnings.append("%s: a set's name is letters, digits, - and _" % key)
    addrs = _addrs(main, "private_participants", p.warnings) if main else []
    if addrs:
        p.sets.append(("private_participants", frozenset(digest(a) for a in addrs), addrs))
    for name in sorted(named):
        got = _addrs(named[name], "private_set." + name, p.warnings)
        if got:
            p.sets.append((name, frozenset(digest(a) for a in got), got))
        else:
            p.warnings.append("private_set.%s names no address; it was ignored" % name)
    if not p.sets:
        p.missing = True
    return p


def doctor_lines(p):
    out = []
    if p.missing:
        out.append("bad\tno private participants are set, so agents get no mail. Add to lockenv.local.cfg "
                   "(not in git): private_participants = you@example.com, partner@example.com")
    for name, _, addrs in p.sets:
        label = "private participants" if name == "private_participants" else "private set %s" % name
        out.append("ok\t%s: %s. Mail only among them is never sent to agents." % (label, ", ".join(addrs)))
    if p.sets:
        out.append("ok\tforwards: %s" % (
            "a third-party message forwarded among them is released on its own (release_private_forwards)"
            if p.release else "forwards among them stay withheld (release_private_forwards = false)"))
    for w in p.warnings:
        out.append("warn\t" + w)
    return out


# ---------------------------------------------------------------- messages

def sender_of(e):
    return e.get("sender") or e.get("creator")


def addr_of(c):
    if isinstance(c, dict):
        return norm_addr(c.get("email_address"))
    return norm_addr(c)


def participants(e):
    """Every address on the message, or None when a header is missing or unreadable."""
    if not isinstance(e, dict):
        return None
    a = addr_of(sender_of(e))
    r = e.get("recipients")
    if a is None or not isinstance(r, dict):
        return None
    out, n = [a], 0
    for key in ("to", "cc", "bcc"):
        lst = r.get(key) or []
        if not isinstance(lst, list):
            return None
        for c in lst:
            x = addr_of(c)
            if x is None:
                return None
            out.append(x)
            n += 1
    return out if n else None


def is_private(e, p):
    if p.missing:
        return True
    addrs = participants(e)
    return addrs is None or p.owner(addrs) is not None


# ---------------------------------------------------------------- quotes

FIELD = re.compile(r"^\s*(?:>\s*)*(?:\*\*)?(From|To|Cc|Sent|Date|Subject|De|Von|Envoyé|Gesendet)(?:\*\*)?\s*:\s*(.*)$", re.I)


def quoted(line):
    return bool(re.match(r"^\s*>", line))


def keys(lines):
    body = [x for x in lines if not (T.OUTLOOK.match(x) or T.OUTLOOK_NEXT.match(x)
                                     or any(q.match(x) for q in T.QUOTE_HEAD))]
    return [n for n in (T.norm(x) for x in body) if len(n) >= 4]


def own_text(body):
    """What a message's author wrote: the lines above its quoted history, not quoted."""
    lines = body.split("\n")
    start = T.quote_start(lines)
    if start is not None:
        lines = lines[:start]
    return "\n".join(x for x in lines if not quoted(x))


def header_at(lines, i):
    """(last header line, fields) when a quote header starts at line i, else None.
    fields are an Original Message or forwarded block's From/To/Cc lines."""
    line = lines[i]
    for n, q in enumerate(T.QUOTE_HEAD):
        if q.match(line):
            return (i, fields_after(lines, i + 1)) if n >= 2 else (i, {})
    if re.match(r"^\s*(>\s*)*On\b", line, re.I) and i + 1 < len(lines) \
            and re.match(r"^.{0,200}\bwrote:\s*$", lines[i + 1], re.I) and len(line) < 300:
        return i + 1, {}
    if T.OUTLOOK.match(line):
        nxt = [x for x in lines[i + 1:i + 5] if x.strip()]
        if sum(1 for x in nxt if T.OUTLOOK_NEXT.match(x)) >= 2:
            return i, fields_after(lines, i)
    return None


def fields_after(lines, j):
    """{"from": ..., "to": ..., "_end": last field line} for the lines from j."""
    out, k, last = {}, j, None
    while k < len(lines) and k - j < 12:
        m = FIELD.match(lines[k])
        if m:
            key = m.group(1).lower()
            key = {"de": "from", "von": "from", "envoyé": "sent", "gesendet": "sent"}.get(key, key)
            out[key] = (out.get(key, "") + " " + m.group(2)).strip()
            last = k
        elif lines[k].strip() and not re.match(r"^\s*>\s*$", lines[k]):
            break
        elif last is not None:
            break
        k += 1
    if out:
        out["_end"] = last
    return out


def block_end(lines, start, after):
    j = after
    while j < len(lines) and not lines[j].strip():
        j += 1
    if quoted(lines[start]) or (j < len(lines) and quoted(lines[j])):
        k = j
        while k < len(lines) and (quoted(lines[k]) or (not lines[k].strip() and k + 1 < len(lines)
                                                         and quoted(lines[k + 1]))):
            k += 1
        return k
    return len(lines)


class Context:
    """What a thread says about its private participants: their names, and the
    words only private messages hold."""

    def __init__(self, entries, held, kept, p):
        self.p = p
        self.names = set()
        for e in entries:
            r = e.get("recipients") if isinstance(e.get("recipients"), dict) else {}
            for c in [sender_of(e)] + [x for k in ("to", "cc", "bcc") for x in (r.get(k) or [])
                                       if isinstance(r.get(k), list)]:
                a = addr_of(c)
                if a is None or not p.member(a):
                    continue
                self.names.add(a.split("@")[0])
                name = T.safe(c.get("name")).lower() if isinstance(c, dict) else ""
                if len(name) >= 3:
                    self.names.add(name)
                    first = name.split()[0]
                    if len(first) >= 3:
                        self.names.add(first)
        self.kept = set()
        for e in kept:
            self.kept |= T.known_lines(own_text(T.strip_markup(body_of(e))))
        self.held = set()
        for e in held:
            self.held |= T.known_lines(own_text(T.strip_markup(body_of(e))))
        self.held -= self.kept

    def author_private(self, text):
        found = [norm_addr(x) for x in EMAILS.findall(text)]
        if found:
            return all(a is not None and self.p.member(a) for a in found)
        low = " ".join(text.lower().split())
        return any(re.search(r"(?<![\w.])%s(?![\w])" % re.escape(n), low) for n in self.names)

    def repeats_held(self, lines):
        k = keys(lines)
        return bool(k) and T.repeats(lines, self.held)

    def block_private(self, header, fields, body):
        if not keys(body) and not fields:
            return False
        if fields:
            frm = [norm_addr(x) for x in EMAILS.findall(fields.get("from", ""))]
            rcpt = [norm_addr(x) for k in ("to", "cc") for x in EMAILS.findall(fields.get(k, ""))]
            if frm and rcpt and None not in frm + rcpt:
                return self.p.owner(frm + rcpt) is not None or self.repeats_held(body)
            author = fields.get("from", "")
        else:
            author = header
        if self.author_private(author):
            # Its recipients are unknown: private unless it repeats a kept message.
            return bool(keys(body)) and (self.repeats_held(body) or not T.repeats(body, self.kept))
        return self.repeats_held(body)


def scrub(text, ctx):
    """text without quotes of private messages, and whether any was found."""
    lines = text.split("\n")
    out, i, found = [], 0, False
    while i < len(lines):
        h = header_at(lines, i)
        if h:
            hdr_end, fields = h
            body_from = fields["_end"] + 1 if fields else hdr_end + 1
            end = block_end(lines, i, body_from)
            header = " ".join(lines[i:hdr_end + 1])
            if ctx.block_private(header, {k: v for k, v in fields.items() if k != "_end"},
                                 lines[body_from:end]):
                found = True
                while out and not out[-1].strip():
                    out.pop()
                if out:
                    out.append("")
                out.append(NOTE)
                if end < len(lines):
                    out.append("")
                i = end
                continue
        elif quoted(lines[i]) and (i == 0 or not quoted(lines[i - 1])):
            j = i
            while j < len(lines) and (quoted(lines[j]) or (not lines[j].strip() and j + 1 < len(lines)
                                                             and quoted(lines[j + 1]))):
                j += 1
            if ctx.repeats_held(lines[i:j]):
                found = True
                out.append(NOTE)
                i = j
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out).strip("\n"), found


def body_of(e):
    body = e.get("body")
    if isinstance(body, str) and body.strip():
        return body
    return T.safe(e.get("summary"))


def screen(entries, p, clean=True):
    """(kept, withheld). In clean mode a kept message loses its quotes of private
    messages; with --full such a message is withheld whole."""
    entries = [e for e in entries if isinstance(e, dict)]
    flags = [is_private(e, p) for e in entries]
    kept0 = [e for e, f in zip(entries, flags) if not f]
    held = [e for e, f in zip(entries, flags) if f]
    ctx = Context(entries, held, kept0, p)
    kept = []
    for e in kept0:
        text, found = scrub(T.strip_markup(body_of(e)), ctx)
        if not found:
            kept.append(e)
        elif clean:
            e2 = dict(e)
            e2["body"], e2["_stripped"] = text, True
            kept.append(e2)
        else:
            held.append(e)
    order = {id(e): n for n, e in enumerate(entries)}
    held.sort(key=lambda e: order.get(id(e), 0))
    return kept, held


# ---------------------------------------------------------------- forwards

FWD_MARKS = [re.compile(r"^\s*-{2,}\s*Forwarded message\s*-{2,}\s*$", re.I),
             re.compile(r"^\s*Begin forwarded message\s*:\s*$", re.I),
             re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.I)]
DATE_FORMATS = ("%b %d, %Y %I:%M %p", "%b %d, %Y %I:%M:%S %p", "%B %d, %Y %I:%M %p",
                "%B %d, %Y %I:%M:%S %p", "%d %b %Y %H:%M", "%d %B %Y %H:%M", "%m/%d/%Y %I:%M %p",
                "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S")


def forward_starts(lines):
    """[(first line, fields)] of each unquoted forwarded block: a Gmail, Apple/HEY
    or Outlook marker, or a bare Outlook From/Sent/To header."""
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        if any(m.match(line) for m in FWD_MARKS):
            f = fields_after(lines, i + 1)
            out.append((i, f))
            i = f["_end"] + 1 if f else i + 1
            continue
        if T.OUTLOOK.match(line):
            nxt = [x for x in lines[i + 1:i + 5] if x.strip()]
            if sum(1 for x in nxt if T.OUTLOOK_NEXT.match(x)) >= 2:
                f = fields_after(lines, i)
                if f and ("sent" in f or "date" in f):
                    out.append((i, f))
                    i = f["_end"] + 1
                    continue
        i += 1
    return out


def parse_when(s):
    s = " ".join(s.replace("\u202f", " ").replace("\xa0", " ").split())
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        if d is not None:
            return d if d.tzinfo else d.astimezone()
    except (TypeError, ValueError, IndexError):
        pass
    t = re.sub(r"^[A-Za-z]+,\s*", "", s)
    t = re.sub(r"\s+at\s+", " ", t)
    t = re.sub(r"\s+(\(?(?!AM\b|PM\b)[A-Z]{2,5}\)?|[+-]\d{4}|GMT[+-]?\d*)$", "", t)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).astimezone()
        except ValueError:
            continue
    return None


def block_headers(f):
    """(from, to, cc, date, subject, sender name) when a forwarded block's own
    headers read cleanly, else None: nothing is released on a guess."""
    if not f or "from" not in f or "to" not in f:
        return None
    frm = EMAILS.findall(f["from"])
    if len(frm) != 1 or norm_addr(frm[0]) is None:
        return None
    lists = []
    for key in ("to", "cc"):
        raw = f.get(key, "")
        found = EMAILS.findall(raw)
        # Every comma-separated part must be an address: "intake@, paralegal" is not.
        parts = [x for x in re.split(r"[,;]", raw) if x.strip()]
        if len(parts) != len(found) or any(norm_addr(x) is None for x in found):
            return None
        lists.append([norm_addr(x) for x in found])
    if not lists[0]:
        return None
    when_ = parse_when(f.get("date") or f.get("sent") or "")
    if when_ is None:
        return None
    name = T.safe(f["from"].split("<", 1)[0].replace("*", "").strip().strip("\"'"), 120)
    if "@" in name:
        name = ""
    subject = J.clean(f.get("subject", "").replace("*", "").strip()) or NO_SUBJECT
    return norm_addr(frm[0]), lists[0], lists[1], when_, subject, name


def released(e, p, ctx, clean, tid, start):
    """Synthetic entries for the third-party blocks forwarded inside e, a message
    private by its own readable headers. Numbered from start."""
    if p.missing or not p.release:
        return []
    addrs = participants(e)
    if addrs is None or p.owner(addrs) is None:
        return []
    lines = T.strip_markup(body_of(e)).split("\n")
    starts = forward_starts(lines)
    out = []
    for k, (m, f) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        h = block_headers(f)
        if h is None:
            continue
        frm, to, cc, when_, subject, name = h
        if p.owner([frm] + to + cc) is not None:
            continue
        text = "\n".join(lines[f["_end"] + 1:end]).strip("\n")
        scrubbed, found = scrub(text, ctx)
        if found:
            if not clean:
                continue
            text = scrubbed
        rid = "fwd-%s-%d" % (tid, start + len(out) + 1)
        if not re.match(r"^[A-Za-z0-9_-]{1,64}$", rid):
            continue
        out.append({"id": rid, "kind": "message", "created_at": when_.isoformat(),
                    "creator": {"name": name, "email_address": frm},
                    "recipients": {"to": [{"email_address": a} for a in to],
                                   "cc": [{"email_address": a} for a in cc], "bcc": []},
                    "subject": subject, "body": text, "_stripped": True, "_released": True})
    return out


def block_matches(r, lk, now=None):
    now = now or datetime.now(timezone.utc)
    when_ = stamp(r["created_at"])
    if when_ is None or when_ < now - timedelta(days=lk["days"]) or when_ > now + timedelta(days=1):
        return False
    frm = r["creator"]["email_address"]
    rcpt = [c["email_address"] for k in ("to", "cc") for c in r["recipients"][k]]
    match, want = lk.get("match", "address"), str(lk.get("address", "")).lower()
    if match == "domain":
        if not (frm.endswith("@" + want) or frm.endswith("." + want)):
            return False
    elif match == "address" and lk.get("dir") == "from":
        if frm != norm_addr(want):
            return False
    elif match == "address" and lk.get("dir") == "to":
        if norm_addr(want) not in rcpt:
            return False
    else:
        return False
    hay = (r["subject"] + "\n" + r["body"]).lower()
    return all(w.lower() in hay for w in lk.get("about") or [])


# ---------------------------------------------------------------- the desk's lookups

def stamp(v):
    s = J.stamp_of(v)
    if s is None and isinstance(v, str) and v.strip():
        try:
            s = parsedate_to_datetime(v.strip())
        except (TypeError, ValueError, IndexError):
            s = None
    if s is not None and s.tzinfo is None:
        s = s.replace(tzinfo=timezone.utc)
    return s


def row_from(kept, lk, now=None):
    """(date, from, subject) from kept messages only, or None when the thread no
    longer matches the lookup without its private messages."""
    now = now or datetime.now(timezone.utc)
    dated = [(stamp(e.get("created_at")), n, e) for n, e in enumerate(kept)]
    dated = [x for x in dated if x[0] is not None]
    if not dated:
        return None
    newest = max(dated, key=lambda x: (x[0], x[1]))
    if newest[0] < now - timedelta(days=lk["days"]):
        return None
    senders = [addr_of(sender_of(e)) or "" for e in kept]
    raw_senders = [str((sender_of(e) or {}).get("email_address") or "").strip().lower()
                   if isinstance(sender_of(e), dict) else "" for e in kept]
    match, want = lk.get("match", "address"), lk["address"]
    if match == "domain":
        if not any(a.endswith("@" + want) or a.endswith("." + want) for a in raw_senders + senders):
            return None
    elif lk.get("dir") == "from":
        if want not in raw_senders and norm_addr(want) not in senders:
            return None
    else:
        rcpt = []
        for e in kept:
            r = e.get("recipients") if isinstance(e.get("recipients"), dict) else {}
            rcpt += [addr_of(c) for k in ("to", "cc", "bcc") for c in (r.get(k) or [])]
        if norm_addr(want) not in rcpt:
            return None
    e = newest[2]
    frm = J.clean(str((sender_of(e) or {}).get("email_address") or "").strip().lower()
                  if isinstance(sender_of(e), dict) else "", 254)
    subject = NO_SUBJECT
    for _, _, x in sorted(dated, key=lambda x: (x[0], x[1]), reverse=True):
        if isinstance(x.get("subject"), str) and x["subject"].strip():
            subject = J.clean(x["subject"])
            break
    return newest[0].astimezone().strftime("%Y-%m-%d %H:%M"), frm, subject


def detail(e):
    s = sender_of(e)
    return {"from": T.person(s) if s else "?", "subject": T.safe(e.get("subject"), 120),
            "date": T.safe(e.get("created_at"), 40)}


def judge_line(job, i, raw_path, md_path, p, cand):
    """One candidate thread of lookup i: K (kept) with its row, or D (dropped)."""
    parts = (cand.rstrip("\n").split("\t") + ["", "", "", ""])[:4]
    tid = parts[0]
    try:
        with open(raw_path, encoding="utf-8", errors="replace") as f:
            entries = T.entries_of(f.read(8000000))
    except (OSError, ValueError):
        return "D\t0\t%s" % json.dumps([{"from": "?", "subject": "(this thread could not be checked)", "date": ""}])
    clean = job.get("clean", True)
    lk = job["lookups"][i]
    # Found only by what a forward inside it says: its own messages did not match.
    # The tag is the last field: bash's read folds an empty sender away, so its
    # position moves. A subject that is only "fwd" errs toward sending less.
    tagged = cand.rstrip("\n").endswith("\tfwd")
    kept, held = screen(entries, p, clean)
    ctx = Context(entries, held, kept, p) if held else None
    rel, n_from = [], {}
    for e in held:
        got = [r for r in released(e, p, ctx, clean, tid, len(rel)) if block_matches(r, lk)]
        n_from[id(e)] = len(got)
        rel += got
    rlines = []
    for r in rel:
        if lk.get("want") == "read":
            path = os.path.join(os.path.dirname(md_path) or ".", "t%d_%s.md" % (i, r["id"]))
            with open(path, "w") as f:
                f.write(T.render_entries([r], clean) + "\n")
            os.chmod(path, 0o600)
        rlines.append("R\t%s\t%s\t%s\t%s" % (
            r["id"], stamp(r["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M"),
            J.clean(r["creator"]["email_address"], 254), J.clean(r["subject"])))

    def details(only):
        out = []
        for e in only:
            d = detail(e)
            if n_from.get(id(e)):
                d["released"] = n_from[id(e)]
            out.append(d)
        return json.dumps(out)

    if tagged:
        # Only the releases may go, and only their wrappers are counted.
        wraps = [e for e in held if n_from.get(id(e))]
        return "\n".join(["D\t%d\t%s" % (len(wraps), details(wraps))] + rlines)
    info = details(held)
    if not kept:
        return "\n".join(["D\t%d\t%s" % (len(held), info)] + rlines)
    at, frm, subject = parts[1], parts[2], parts[3]
    if held:
        row = row_from(kept, lk)
        if row is None:
            return "\n".join(["D\t%d\t%s" % (len(held), info)] + rlines)
        at, frm, subject = row
    if lk.get("want") == "read":
        with open(md_path, "w") as f:
            f.write(T.render_entries(kept, clean) + "\n")
        os.chmod(md_path, 0o600)
    return "\n".join(["K\t%s\t%s\t%s\t%s\t%d\t%s" % (tid, at, frm, subject, len(held), info)] + rlines)


def _judged(lines, mx):
    """(rows, more, counted lines): the first mx kept or released, and what was
    looked at before the next. A released row carries a fifth field."""
    rows, more, counted = [], False, []
    for line in lines:
        f = line.rstrip("\n").split("\t")
        if (f[0] == "K" and len(f) >= 7) or (f[0] == "R" and len(f) >= 5):
            if len(rows) < mx:
                rows.append("\t".join(f[1:5]) + ("\treleased" if f[0] == "R" else ""))
                counted.append(f)
            else:
                more = True
                break
        elif f[0] in ("D", "U"):
            counted.append(f)
    return rows, more, counted


def rows(job, i, lines):
    out, more, counted = _judged(lines, job["lookups"][i]["max"])
    held = sum(int(f[5]) if f[0] == "K" else int(f[1]) for f in counted if f[0] in ("K", "D"))
    n = sum(1 for r in out if r.endswith("\treleased"))
    if more:
        out.append("MORE")
    out.append("WITHHELD\t%d" % held)
    out.append("RELEASED\t%d" % n)
    return out


def note(job, work):
    """For your human's eyes only: what was withheld from each lookup."""
    out = []
    for i, lk in enumerate(job["lookups"]):
        try:
            with open(os.path.join(work, "j%d.txt" % i)) as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        _, _, counted = _judged(lines, lk["max"])
        msgs, unread, rel = [], 0, []
        for f in counted:
            if f[0] == "U":
                unread += 1
                continue
            if f[0] == "R":
                rel.append(f)
                continue
            try:
                msgs += json.loads(f[6] if f[0] == "K" else f[2])
            except (IndexError, ValueError):
                pass
        if not msgs and not unread and not rel:
            continue
        if msgs:
            out.append("  %d. %d message%s withheld as private:" % (i + 1, len(msgs), "" if len(msgs) == 1 else "s"))
            for m in msgs[:20]:
                out.append("       %s  %s  %s" % (T.safe(m.get("date"), 40), T.safe(m.get("from"), 120),
                                                  T.safe(m.get("subject"), 120) or "(no subject)"))
                if m.get("released"):
                    out.append("         (it forwards %d third-party message%s; see below)" % (
                        m["released"], "" if m["released"] == 1 else "s"))
            if len(msgs) > 20:
                out.append("       ...and %d more" % (len(msgs) - 20))
        if rel:
            out.append("  %d. %d forwarded third-party message%s would be released, alone:" % (
                i + 1, len(rel), "" if len(rel) == 1 else "s"))
            for f in rel:
                out.append("       %s  %s  %s" % (T.safe(f[2], 40), T.safe(f[3], 120), T.safe(f[4], 120)))
        if unread:
            out.append("  %d. %d matching thread%s could not be read, so %s left out." % (
                i + 1, unread, "" if unread == 1 else "s", "it was" if unread == 1 else "they were"))
    return "\n".join(out)


# ---------------------------------------------------------------- attachments and sent checks

def _rows_of(text):
    try:
        obj = json.loads(text)
    except ValueError:
        return []
    if isinstance(obj, dict):
        obj = obj.get("data", [])
    return [r for r in obj if isinstance(r, dict) and r.get("id")] if isinstance(obj, list) else []


def _names(entries):
    out = set()
    for e in entries:
        for a in e.get("attachments") or []:
            n = a.get("filename") if isinstance(a, dict) else a
            if n:
                out.add(str(n))
    return out


def attachment_ids(thread_path, list_text, p):
    """(ids of attachments on kept messages, how many were withheld). ids is None
    when every message in the thread is private: refuse it like an unknown id."""
    listing = _rows_of(list_text)
    try:
        with open(thread_path, encoding="utf-8", errors="replace") as f:
            entries = T.entries_of(f.read(8000000))
    except (OSError, ValueError):
        return [], len(listing)
    kept, held = screen(entries, p, clean=True)
    if not kept:
        return None, len(listing)
    if not held:
        return [str(r["id"]) for r in listing], 0
    kept_ids = {str(e.get("id")) for e in kept}
    held_ids = {str(e.get("id")) for e in held}
    kept_names, held_names = _names(kept), _names(held)
    out = []
    for r in listing:
        rid = str(r["id"])
        owner = r.get("entry_id") or r.get("message_id")
        if owner is None and isinstance(r.get("entry"), dict):
            owner = r["entry"].get("id")
        owner = str(owner) if owner is not None else re.split(r"[.:/]", rid, 1)[0]
        if owner in kept_ids:
            out.append(rid)
        elif owner in held_ids:
            continue
        elif str(r.get("filename")) in kept_names and str(r.get("filename")) not in held_names:
            out.append(rid)
    return out, len(listing) - len(out)


def strip_doc(raw, p):
    """The thread JSON with its private messages taken out, in the same shape."""
    data = json.loads(raw)

    def keep(lst):
        return [e for e in lst if isinstance(e, dict) and not is_private(e, p)]

    if isinstance(data, list):
        return json.dumps(keep(data))
    inner = data.get("data", data) if isinstance(data, dict) else None
    if isinstance(inner, list):
        data["data"] = keep(inner)
    elif isinstance(inner, dict):
        for k in ("entries", "messages"):
            if isinstance(inner.get(k), list):
                inner[k] = keep(inner[k])
                break
        else:
            raise ValueError("no entries")
    else:
        raise ValueError("no entries")
    return json.dumps(data)


# ---------------------------------------------------------------- command line

def main(argv):
    if not argv:
        sys.stderr.write(__doc__ or "")
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "judge":
        p = load(rest[0])
        with open(rest[1]) as f:
            job = json.load(f)
        print(judge_line(job, int(rest[2]), rest[3], rest[4], p, sys.stdin.readline()))
    elif cmd == "rows":
        with open(rest[0]) as f:
            job = json.load(f)
        for r in rows(job, int(rest[1]), sys.stdin.read().splitlines()):
            print(r)
    elif cmd == "note":
        with open(rest[0]) as f:
            job = json.load(f)
        text = note(job, rest[1])
        if text:
            print(text)
    elif cmd == "attachments":
        with open(rest[2], encoding="utf-8", errors="replace") as f:
            listing = f.read(8000000)
        ids, held = attachment_ids(rest[1], listing, load(rest[0]))
        with open(rest[3], "w") as f:
            f.write("".join(x + "\n" for x in ids or []))
        print(held)
        return 3 if ids is None else 0
    elif cmd == "strip":
        with open(rest[1], encoding="utf-8", errors="replace") as f:
            print(strip_doc(f.read(8000000), load(rest[0])))
    elif cmd == "ready":
        return 1 if load(rest[0]).missing else 0
    elif cmd == "doctor":
        for line in doctor_lines(load(rest[0])):
            print(line)
    else:
        sys.stderr.write("private.py: unknown command %s\n" % cmd)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
