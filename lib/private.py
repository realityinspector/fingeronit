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
    kept, held = screen(entries, p, clean)
    info = json.dumps([detail(e) for e in held])
    if not kept:
        return "D\t%d\t%s" % (len(held), info)
    at, frm, subject = parts[1], parts[2], parts[3]
    if held:
        row = row_from(kept, lk)
        if row is None:
            return "D\t%d\t%s" % (len(held), info)
        at, frm, subject = row
    if lk.get("want") == "read":
        with open(md_path, "w") as f:
            f.write(T.render_entries(kept, clean) + "\n")
        os.chmod(md_path, 0o600)
    return "K\t%s\t%s\t%s\t%s\t%d\t%s" % (tid, at, frm, subject, len(held), info)


def _judged(lines, mx):
    """(rows, more, counted lines): the first mx kept, and what was looked at before the next."""
    rows, more, counted = [], False, []
    for line in lines:
        f = line.rstrip("\n").split("\t")
        if f[0] == "K" and len(f) >= 7:
            if len(rows) < mx:
                rows.append("\t".join(f[1:5]))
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
    if more:
        out.append("MORE")
    out.append("WITHHELD\t%d" % held)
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
        msgs, unread = [], 0
        for f in counted:
            if f[0] == "U":
                unread += 1
                continue
            try:
                msgs += json.loads(f[6] if f[0] == "K" else f[2])
            except (IndexError, ValueError):
                pass
        if not msgs and not unread:
            continue
        if msgs:
            out.append("  %d. %d message%s withheld as private:" % (i + 1, len(msgs), "" if len(msgs) == 1 else "s"))
            for m in msgs[:20]:
                out.append("       %s  %s  %s" % (T.safe(m.get("date"), 40), T.safe(m.get("from"), 120),
                                                  T.safe(m.get("subject"), 120) or "(no subject)"))
            if len(msgs) > 20:
                out.append("       ...and %d more" % (len(msgs) - 20))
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
