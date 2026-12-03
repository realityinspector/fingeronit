"""fingeronit threads: turn a provider's thread JSON into the text a reader gets.

Each message is headed with From, To, Cc and Bcc (as the mail service recorded
them; Bcc is only ever known for mail your human sent), its date and id.

Clean mode (--clean) makes a long thread readable without repeating itself:
  - Quoted history is removed when it repeats a message already in the thread.
    A reply usually carries the whole conversation below it ("On ... wrote:",
    "-----Original Message-----", Outlook's From/Sent block, "> " lines), so a
    ten-message thread otherwise holds the first message ten times. A quote of
    something not in the thread is kept: it is new to the reader.
  - Markup is stripped the way bleach strips it: every HTML tag and comment
    goes, script/style/head go with their contents, links keep their address
    as [text](url), entities are decoded. Images and tracking pixels go, and so
    do invisible characters (zero-width spaces, soft hyphens, preheader padding).

Usage (python3 -I thread.py CMD ...):
  render FILE [--clean] [--private CFG]
                          the provider's `thread read --json` output -> Markdown;
                          with --private, messages only among the private
                          participants in CFG (lib/private.py) are left out
  clean                   any text on stdin -> the same text, cleaned
"""
import html
import json
import re
import sys

# ---------------------------------------------------------------- markup

TAGS = set("""
a abbr acronym address area article aside audio b base bdi bdo big blockquote body
br button canvas caption center cite code col colgroup data dd del details dfn dialog
div dl dt em embed fieldset figcaption figure font footer form frame frameset h1 h2 h3
h4 h5 h6 head header hr html i iframe img input ins kbd label legend li link main map
mark meta meter nav noscript object ol optgroup option output p param picture pre
progress q rp rt ruby s samp script section select small source span strike strong
style sub summary sup svg table tbody td template textarea tfoot th thead time title tr
track tt u ul var video wbr xml o:p v:shape
""".split())
DROP_WITH_CONTENT = ("script", "style", "head", "title", "template", "noscript", "svg", "xml")
BLOCK = set("address article aside blockquote br center dd div dl dt figure footer form "
            "h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section table tr ul".split())
_NAME = r"(?:%s)" % "|".join(sorted((re.escape(t) for t in TAGS), key=len, reverse=True))
TAG = re.compile(r"</?\s*(%s)(?=[\s/>])(?:[^<>\"']|\"[^\"]*\"|'[^']*')*/?\s*>" % _NAME, re.I)
LINK = re.compile(r"<a\b[^>]*?\bhref\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)[^>]*>(.*?)</a\s*>", re.I | re.S)
COMMENT = re.compile(r"<!--.*?(?:-->|$)|<!\[CDATA\[.*?\]\]>|<!doctype[^>]*>|<\?xml[^>]*\?>", re.I | re.S)
MD_IMAGE = re.compile(r"!\[([^\]]*)\]\((?:[^()\s]|\([^()]*\))*(?:\s+\"[^\"]*\")?\)")
INVISIBLE = re.compile("[­͏؜ᅟᅠ឴឵᠎​-‏"
                       "‪-‮⁠-⁤⁪-⁯ㅤ﻿ﾠ]")


def strip_markup(text):
    if "<" in text:
        text = COMMENT.sub("", text)
        for t in DROP_WITH_CONTENT:
            text = re.sub(r"<%s\b[^>]*>.*?</%s\s*>" % (re.escape(t), re.escape(t)), "", text,
                          flags=re.I | re.S)

        def link(m):
            url = m.group(1).strip("\"'")
            label = TAG.sub("", m.group(2)).strip()
            if not re.match(r"(?i)(https?|mailto):", url):
                return label
            return label if not label or label == url else "[%s](%s)" % (label, url)
        text = LINK.sub(link, text)

        def tag(m):
            return "\n" if m.group(1).lower() in BLOCK else ""
        text = TAG.sub(tag, text)
    if "&" in text:
        text = html.unescape(text)
    text = MD_IMAGE.sub(lambda m: "[image: %s]" % m.group(1).strip() if m.group(1).strip() else "", text)
    text = INVISIBLE.sub("", text).replace("\xa0", " ")
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")


# ---------------------------------------------------------------- quoted history

QUOTE_HEAD = [
    re.compile(r"^\s*(>\s*)*On\b.{3,300}\bwrote:\s*$", re.I),
    re.compile(r"^\s*(>\s*)*(Le|Am|El|Il|Op|Em)\b.{3,300}(a écrit|schrieb|escribió|ha scritto|schreef|escreveu)\s*:\s*$", re.I),
    re.compile(r"^\s*-{2,}\s*(Original Message|Forwarded message|Reply message)\s*-{2,}\s*$", re.I),
    re.compile(r"^\s*_{8,}\s*$"),
]
OUTLOOK = re.compile(r"^\s*(\*\*)?(From|De|Von)(\*\*)?\s*:", re.I)
OUTLOOK_NEXT = re.compile(r"^\s*(\*\*)?(Sent|Date|Envoyé|Gesendet|To|Subject)(\*\*)?\s*:", re.I)


def norm(line):
    line = re.sub(r"^\s*(>\s*)+", "", line)
    line = re.sub(r"\\(.)", r"\1", line)  # Markdown escapes, as HEY writes them
    line = re.sub(r"[*_`#]+", "", line)
    return " ".join(line.lower().split())


def known_lines(text):
    return {n for n in (norm(x) for x in text.split("\n")) if len(n) >= 4}


def repeats(lines, seen):
    """Most of these lines are already in the thread."""
    # Header lines of a quote (From:, Sent:, "On ... wrote:") say nothing about its content.
    body = [x for x in lines if not (OUTLOOK.match(x) or OUTLOOK_NEXT.match(x)
                                     or any(p.match(x) for p in QUOTE_HEAD))]
    keys = [n for n in (norm(x) for x in body) if len(n) >= 4]
    if not keys:
        return True
    hit = sum(1 for k in keys if k in seen)
    return hit >= max(1, int(len(keys) * 0.6 + 0.999))


def quote_start(lines):
    """Index where trailing quoted history starts, or None."""
    for i, line in enumerate(lines):
        if any(p.match(line) for p in QUOTE_HEAD):
            return i
        # "On Mon, 3 Jan 2026 at 10:00, Pat <pat@x>" / "wrote:" split over two lines
        if re.match(r"^\s*(>\s*)*On\b", line, re.I) and i + 1 < len(lines) \
                and re.match(r"^.{0,200}\bwrote:\s*$", lines[i + 1], re.I) and len(line) < 300:
            return i
        if OUTLOOK.match(line):
            nxt = [x for x in lines[i + 1:i + 5] if x.strip()]
            if sum(1 for x in nxt if OUTLOOK_NEXT.match(x)) >= 2:
                return i
    return None


def drop_repeats(body, seen):
    lines = body.split("\n")
    note = "[quoted earlier message removed]"
    start = quote_start(lines)
    if start is not None and repeats(lines[start + 1:], seen):
        lines = lines[:start]
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ["", note]
    # Runs of "> " lines anywhere else: drop the long ones that only repeat the thread.
    out, i = [], 0
    while i < len(lines):
        if re.match(r"^\s*>", lines[i]):
            j = i
            while j < len(lines) and (re.match(r"^\s*>", lines[j]) or
                                      (not lines[j].strip() and j + 1 < len(lines) and re.match(r"^\s*>", lines[j + 1]))):
                j += 1
            run = lines[i:j]
            if len([x for x in run if norm(x)]) >= 3 and repeats(run, seen):
                if not (out and out[-1] == note):
                    out.append(note)
            else:
                out.extend(run)
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out).strip("\n")


# ---------------------------------------------------------------- rendering

def safe(s, cap=500):
    s = "" if s is None else str(s)
    return " ".join("".join(ch for ch in s if ch.isprintable() or ch == " ").split())[:cap]


def person(c):
    if not isinstance(c, dict):
        return safe(c)
    name, addr = safe(c.get("name")), safe(c.get("email_address"))
    if addr and name and name.lower() != addr.lower():
        return "%s <%s>" % (name, addr)
    return addr or name or "?"


def people(lst):
    return ", ".join(person(c) for c in lst) if isinstance(lst, list) else ""


def entries_of(raw):
    data = json.loads(raw)
    if isinstance(data, dict):
        data = data.get("data", data)
    if isinstance(data, dict):
        data = data.get("entries") or data.get("messages") or []
    if not isinstance(data, list):
        raise ValueError("no entries")
    return [e for e in data if isinstance(e, dict)]


def render(raw, clean=False, priv=None):
    """priv: lib/private.py's sets. Given, private messages are left out (and
    text that cannot be screened is not shown at all)."""
    try:
        entries = entries_of(raw)
    except ValueError:
        if priv is not None:
            return ""
        # Not JSON (an older provider): the text as it came, cleaned if asked.
        return strip_markup(raw) if clean else raw.rstrip("\n")
    if priv is not None:
        import private
        entries, _ = private.screen(entries, priv, clean)
    return render_entries(entries, clean)


def render_entries(entries, clean=False):
    out, seen = [], set()
    for e in entries:
        sender = e.get("sender") or e.get("creator") or {}
        kind = safe(e.get("kind") or "message")
        when, eid = safe(e.get("created_at")), safe(e.get("id"))
        if kind == "message":
            head = ["## From: %s — %s (#%s)" % (person(sender), when, eid)]
        else:
            head = ["## %s by %s — %s (#%s), never emailed" % (kind.replace("_", " ").capitalize(),
                                                               person(sender), when, eid)]
        got = e.get("recipients")
        rcpt: dict = got if isinstance(got, dict) else {}
        for key, label in (("to", "To"), ("cc", "Cc"), ("bcc", "Bcc")):
            if rcpt.get(key):
                head.append("%s: %s" % (label, people(rcpt[key])))
        if e.get("subject"):
            head.append("Subject: %s" % safe(e["subject"]))
        body = e.get("body")
        if not isinstance(body, str) or not body.strip():
            body = safe(e.get("summary")) or "*(%s)*" % ("body not read: " + safe(e.get("body_state"))
                                                       if e.get("body_state") not in (None, "hydrated")
                                                       else "empty body")
        if clean:
            if not e.get("_stripped"):
                body = strip_markup(body)
            whole = body
            body = drop_repeats(body, seen)
            seen |= known_lines(whole)
        atts = e.get("attachments")
        if isinstance(atts, list) and atts:
            body += "\n\nAttachments: " + ", ".join(safe(a.get("filename") if isinstance(a, dict) else a)
                                                   for a in atts)
        out.append("\n".join(head) + "\n\n" + body.strip("\n"))
    return "\n\n---\n\n".join(out)


def main(argv):
    if not argv:
        sys.stderr.write(__doc__ or "")
        return 2
    if argv[0] == "render" and len(argv) >= 2:
        with open(argv[1], encoding="utf-8", errors="replace") as f:
            raw = f.read(8000000)
        priv = None
        if "--private" in argv[2:]:
            import private
            priv = private.load(argv[argv.index("--private") + 1])
        sys.stdout.write(render(raw, "--clean" in argv[2:], priv) + "\n")
        return 0
    if argv[0] == "clean":
        sys.stdout.write(strip_markup(sys.stdin.read(8000000)) + "\n")
        return 0
    sys.stderr.write("thread.py: unknown command\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
