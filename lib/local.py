"""fingeronit nl: plain-language requests, turned into fingeronit commands by a
local model (Ollama, on this Mac only).

The model never touches mail or settings itself. It does two small jobs:
  1. plan:    one sentence -> a small JSON plan (find, config, status, ...).
              Python checks and tidies the plan; the human sees the exact
              fingeronit command and says yes before anything runs.
  2. extract: after an approved find, the question and one short excerpt at a
              time -> an answer plus a word-for-word quote. The quote must be in
              the mail and contain the answer, or the answer is thrown away.

Both keep the prompt small (a few thousand tokens), so a modest local model
with a short context does not lose the thread.

Usage (python3 -I local.py CMD ...):
  plan CFG SENTENCE...      -> plan JSON on stdout (exit 3: model unavailable, 4: not understood)
  extract CFG ANSWERFILE    -> question on stdin; prints the answer (exit 6: not found)
  list ANSWERFILE           -> the threads a find returned, one per line (exit 6: none)
  show ANSWERFILE           -> the same, then each thread's text
  setting-show CFG          -> plan JSON on stdin; prints the change
  setting-apply CFG         -> plan JSON on stdin; writes it to CFG
  ping CFG                  -> checks Ollama and the model (exit 3 if not ready)
"""
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job  # noqa: E402
import draft  # noqa: E402

DEFAULTS = {"local_model": "gemma4:12b-it-qat", "local_url": "http://127.0.0.1:11434",
            "local_timeout": "240", "local_ctx": "8192"}
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "[::1]")


class Unavailable(Exception):
    """The local model cannot be reached or is missing (exit 3)."""


class NotUnderstood(Exception):
    """The sentence could not be turned into a plan (exit 4)."""


def settings(cfg):
    out = dict(DEFAULTS)
    for line in job.cfg_lines(cfg):
        k, sep, v = line.partition("=")
        if sep and k.strip() in DEFAULTS and v.strip() and not line.lstrip().startswith("#"):
            out[k.strip()] = v.strip()
    host = urllib.parse.urlparse(out["local_url"]).hostname or ""
    if host not in LOCAL_HOSTS:
        raise Unavailable("local_url must point at this Mac (127.0.0.1), not %s: mail text is sent "
                          "to the model, so it never leaves the machine" % host)
    for k in ("local_timeout", "local_ctx"):
        if not out[k].isdigit():
            out[k] = DEFAULTS[k]
    return out


# ---------------------------------------------------------------- talking to Ollama

def chat(cfg, messages, schema, num_predict=300):
    s = settings(cfg)
    body = {"model": s["local_model"], "messages": messages, "stream": False, "format": schema,
            "think": False, "keep_alive": "15m",
            "options": {"temperature": 0, "num_ctx": int(s["local_ctx"]), "num_predict": num_predict}}
    req = urllib.request.Request(s["local_url"].rstrip("/") + "/api/chat",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=int(s["local_timeout"])) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error", "")
        except Exception:
            msg = ""
        if e.code == 404 or "not found" in msg:
            raise Unavailable("the model %s is not installed. Run: ollama pull %s\n"
                              "(or pick another: fingeronit nl \"use granite4.2:8b as the local model\")"
                              % (s["local_model"], s["local_model"]))
        raise Unavailable("Ollama answered %d: %s" % (e.code, msg or e.reason))
    except (urllib.error.URLError, ConnectionError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise Unavailable("the local model took over %ss. It may still be loading: try again in a "
                              "minute. If it keeps happening, raise local_timeout or use a smaller model "
                              "(granite4.2:8b)." % s["local_timeout"])
        raise Unavailable("Ollama is not running at %s. Start it (open -a Ollama, or ollama serve), "
                          "then try again." % s["local_url"])
    except (socket.timeout, TimeoutError):
        raise Unavailable("the local model took over %ss. It may still be loading: try again in a "
                          "minute, or raise local_timeout in lockenv.cfg." % s["local_timeout"])
    except ValueError:
        raise Unavailable("Ollama sent something that is not JSON")
    text = ((data.get("message") or {}).get("content") or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise NotUnderstood("the local model did not answer in JSON")


def ping(cfg):
    s = settings(cfg)
    try:
        with urllib.request.urlopen(s["local_url"].rstrip("/") + "/api/tags", timeout=5) as r:
            tags = json.loads(r.read().decode())
    except Exception:
        raise Unavailable("Ollama is not running at %s. Start it (open -a Ollama, or ollama serve)."
                          % s["local_url"])
    names = [m.get("name") for m in tags.get("models", [])]
    want = s["local_model"]
    if want not in names and want + ":latest" not in names:
        raise Unavailable("the model %s is not installed. Run: ollama pull %s (installed: %s)"
                          % (want, want, ", ".join(n for n in names if n) or "none"))
    return want


# ---------------------------------------------------------------- 1. plan

SETTINGS = {
    "idle_minutes": ("int", 0, 240, "minutes before an open session closes itself (0 = never)"),
    "agent_max_days": ("int", 1, job.CEILING["agent_max_days"], "how far back agents may look"),
    "agent_max_threads": ("int", 1, job.CEILING["agent_max_threads"], "threads per agent lookup"),
    "agent_max_lookups": ("int", 1, job.CEILING["agent_max_lookups"], "lookups per agent request"),
    "agent_max_chars": ("int", 1000, job.CEILING["agent_max_chars"], "text an agent may get per request"),
    "agent_drafts_per_hour": ("int", 1, draft.CEILING["agent_drafts_per_hour"], "agent drafts an hour"),
    "agent_draft_max_files": ("int", 1, draft.CEILING["agent_draft_max_files"], "files per agent draft"),
    "agent_draft_max_mb": ("int", 1, 10000, "your own cap on draft attachments, in MB"),
    "agent_draft_folders": ("folder", 0, 0, "a folder agents may attach files from"),
    "local_model": ("model", 0, 0, "the Ollama model fingeronit nl uses"),
}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["find", "config", "status", "doctor", "desk", "help"]},
        "sender": {"type": "string"},
        "words": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "days": {"type": "integer"},
        "want": {"type": "string", "enum": ["list", "read"]},
        "question": {"type": "string"},
        "setting": {"type": "string", "enum": [""] + sorted(SETTINGS)},
        "value": {"type": "string"},
    },
    # Every field is required. Letting the model leave fields out saves a few
    # tokens, but small models then drop the question and want fields (measured).
    "required": ["intent", "sender", "words", "days", "want", "question", "setting", "value"],
}

PLAN_PROMPT = """You turn one request about the user's own email into JSON for fingeronit, a read-only mail tool. Reply with the JSON only.

intent:
- find: search the user's mail.
  sender: who sent it. One lowercase company or person name ("hyatt"), a domain ("hyatt.com") or a full address. "" if not said.
  words: 0 to 3 words the email itself would contain. Never the sender, never filler (email, mail, number, my, all, find, info). Fewer is better.
  days: how far back. Default 365. "all", "ever", "any time" = 3650. "last week" = 7. "this month" = 31. "this year" = 365.
  want: "read" when the user wants a fact from inside an email (a number, code, date, amount, address, link). "list" when they want to see which emails there are.
  question: the fact to find, as a short question. "" for list.
- config: change a fingeronit setting. setting: one of %s. value: the new value only (a number, a folder path or a model name).
- status: is fingeronit working, which account. doctor: check or diagnose problems. desk: let agents ask, open the desk.
- help: anything else, and anything that sends, replies, deletes, archives or moves mail (fingeronit cannot).
Unused fields: "" or [] or 0."""

EXAMPLES = [
    ("find all the emails from Hyatt",
     {"intent": "find", "sender": "hyatt", "words": [], "days": 3650, "want": "list", "question": ""}),
    ("what's my Hyatt Global Rewards number",
     {"intent": "find", "sender": "hyatt", "words": ["rewards"], "days": 3650, "want": "read",
      "question": "What is my Hyatt rewards member number?"}),
    ("when does my Delta flight to Denver leave",
     {"intent": "find", "sender": "delta", "words": ["denver"], "days": 90, "want": "read",
      "question": "When does the Delta flight to Denver depart?"}),
    ("show me invoices from billing@acme.com this month",
     {"intent": "find", "sender": "billing@acme.com", "words": ["invoice"], "days": 31, "want": "list",
      "question": ""}),
    ("let agents look back 180 days",
     {"intent": "config", "setting": "agent_max_days", "value": "180"}),
    ("reply to Pat and say yes", {"intent": "help"}),
]


def full(p):
    base = {"intent": "help", "sender": "", "words": [], "days": 0, "want": "list", "question": "",
            "setting": "", "value": ""}
    base.update(p)
    return base


FILLER = set(job.WEAK) | set("""number numbers code codes id ids my mine account info information details
find show get look search emails mail message messages member membership program please me""".split())
SENDER_STOP = set("the from by a an team inc llc ltd co company group hotels hotel airlines airline bank "
                  "support noreply no-reply newsletter official customer service".split())


def tidy_sender(s):
    s = (s or "").strip().strip("\"'<>").lower()
    if not s:
        return ""
    if job.ADDRESS.match(s):
        return s
    if job.DOMAIN.match(s.lstrip("@")):
        return s.lstrip("@")
    for w in re.findall(r"[a-z0-9][a-z0-9&'.-]*[a-z0-9]", s):
        if w not in SENDER_STOP and w not in job.WEAK and len(w) >= 3:
            return w
    return ""


def tidy_words(words, sender):
    out = []
    for w in words if isinstance(words, list) else []:
        for t in re.findall(r"[^\W_][\w.'&+-]*[^\W_]|[^\W_]", str(w).lower()):
            if len(t) >= 3 and t not in FILLER and t != sender and t not in sender.split(".") \
                    and job.WORD.match(t) and t not in out:
                out.append(t)
    return out[:3]


def quoted(a):
    return "'%s'" % a.replace("'", "'\\''") if re.search(r"[^\w@./:-]", a) else a


ASKS = re.compile(r"^(what|what's|whats|when|where|which|who|how|is|are|does|do|did)\b|\?\s*$|"
                  r"\bmy\b.{0,60}\b(number|code|id|pin|password|confirmation|balance|address|date|time)\b", re.I)


def find_plan(p, sentence):
    sender = tidy_sender(p.get("sender"))
    words = tidy_words(p.get("words"), sender)
    question = " ".join(str(p.get("question") or "").split())[:200]
    if not question and ASKS.search(sentence) and not re.match(r"(?i)^(find|show|list|get)\b.*\b(emails|mails|messages|threads)\b", sentence):
        question = sentence  # a question, whatever the model said: read, and look for the answer
    want = "read" if (p.get("want") == "read" or question) else "list"
    if want == "read" and not question:
        question = sentence
    try:
        days = int(p.get("days") or 365)
    except (TypeError, ValueError):
        days = 365
    days = max(1, min(days, job.HUMAN["days"]))
    if not sender and not words:
        raise NotUnderstood("say who sent it or what it is about, for example "
                            "\"find the emails from Hyatt\"")
    each = 5 if want == "read" else 25
    first = {"sender": sender, "about": words, "days": days, "want": want, "max": each}
    lookups = [first]
    if sender and words:
        # The words may be wrong ("Global Rewards" is now "World of Hyatt"): also
        # look at the sender's own threads. One Touch ID covers both.
        lookups.append({"sender": sender, "about": [], "days": days, "want": want, "max": each})
    req = {"purpose": sentence[:240], "lookups": lookups, "chars": 60000 if want == "read" else 20000}
    checked = job.human_check(req)  # the same rules fingeronit find applies
    cmd = ["fingeronit", "find"]
    for n, lk in enumerate(lookups):
        if n:
            cmd.append("--then")
        if lk["sender"]:
            cmd += ["--sender", lk["sender"]]
        if lk["about"]:
            cmd += ["--about", " ".join(lk["about"])]
        cmd += ["--days", str(lk["days"]), "--max", str(lk["max"])]
        if want == "read":
            cmd.append("--read")
    lines = ["Search your mail:"] + ["  %d. %s" % (n, job.one_line(lk)) for n, lk in enumerate(checked["lookups"], 1)]
    if question:
        lines.append("Then the local model reads them and looks for: %s" % question)
    return {"intent": "find", "find": req, "question": question if want == "read" else "",
            "summary": "\n".join(lines), "command": " ".join(quoted(a) for a in cmd)}


def setting_value(key, value):
    kind, lo, hi, _ = SETTINGS[key]
    value = str(value or "").strip()
    if kind == "int":
        m = re.search(r"\d+", value)
        if not m:
            raise job.Refused("%s needs a number" % key)
        n = int(m.group(0))
        if not lo <= n <= hi:
            raise job.Refused("%s must be %d to %d" % (key, lo, hi))
        return str(n)
    if kind == "folder":
        path = os.path.realpath(os.path.expanduser(value.strip("\"'")))
        if not os.path.isdir(path):
            raise job.Refused("%s is not a folder on this Mac" % value)
        if not draft.allowable(path):
            raise job.Refused("%s cannot be allowed: it must be a folder inside your home folder, "
                              "not your home folder itself or a private one" % path)
        return path
    if not re.match(r"^[a-z0-9][a-z0-9._:/-]{0,80}$", value.lower()):
        raise job.Refused("%r is not an Ollama model name" % value)
    return value.lower()


def config_plan(p):
    key = p.get("setting") or ""
    if key not in SETTINGS:
        raise NotUnderstood("that is not a setting fingeronit nl can change. It can change: "
                            + ", ".join(sorted(SETTINGS)))
    value = setting_value(key, p.get("value"))
    what = SETTINGS[key][3]
    if key == "agent_draft_folders":
        summary = "Let agents attach files from %s (adds it to agent_draft_folders)." % value
    else:
        summary = "Set %s (%s) to %s." % (key, what, value)
    return {"intent": "config", "setting": key, "value": value, "summary": summary,
            "command": "edit lockenv.cfg: %s = %s" % (key, value)}


SIMPLE = {"status": ("Show fingeronit's status: provider, seal, door.", "fingeronit status"),
          "doctor": ("Check fingeronit and its tools. It never unlocks.", "fingeronit doctor"),
          "desk": ("Open the desk so agents can ask, in its own Terminal window.", "./fingeronit-desk.sh")}


# Checked before any model sees the sentence: fingeronit only reads, whatever a
# small model might make of "delete all the emails from Hyatt".
WRITE_VERBS = ("send", "reply", "respond", "forward", "delete", "remove", "trash", "archive",
               "unsubscribe", "move", "label", "mark", "compose", "write", "draft", "answer", "email")
LEAD = re.compile(r"^(?:(?:please|can you|could you|would you|i want to|i'd like to|go|and|then|now)[\s,]+)*"
                  r"([a-z]+)\b(?:\s+(\w+))?", re.I)


def writes(sentence):
    m = LEAD.match(sentence.strip())
    if not m:
        return False
    verb, nxt = m.group(1).lower(), (m.group(2) or "").lower()
    if verb in ("emails", "mails", "messages"):
        return False
    if verb == "email":
        # "email from hyatt" is a noun; "email my mom" is a verb.
        return nxt not in ("from", "about", "with", "to", "that", "where", "")
    return verb in WRITE_VERBS or verb.rstrip("s") in WRITE_VERBS


def plan(cfg, sentence):
    sentence = " ".join(sentence.split())
    if writes(sentence):
        return {"intent": "help", "summary": "", "command": ""}
    if not sentence:
        raise NotUnderstood("say what you want, for example: fingeronit nl \"find the emails from Hyatt\"")
    if len(sentence) > 400:
        raise NotUnderstood("one sentence, please (400 characters at most)")
    msgs = [{"role": "system", "content": PLAN_PROMPT % ", ".join(sorted(SETTINGS))}]
    for q, a in EXAMPLES:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(full(a))}]
    msgs.append({"role": "user", "content": sentence})
    last, p = None, None
    for _ in range(2):
        try:
            p = chat(cfg, msgs, PLAN_SCHEMA, 200)
            if not isinstance(p, dict):
                raise NotUnderstood("the local model's plan was not an object")
            intent = p.get("intent")
            if intent == "find":
                return find_plan(p, sentence)
            if intent == "config":
                return config_plan(p)
            if intent in SIMPLE:
                summary, command = SIMPLE[intent]
                return {"intent": intent, "summary": summary, "command": command}
            return {"intent": "help", "summary": "", "command": ""}
        except (NotUnderstood, job.Refused) as e:
            last = e
            msgs.append({"role": "assistant", "content": json.dumps(p) if p is not None else "{}"})
            msgs.append({"role": "user", "content": "That did not work: %s. Try again, same JSON shape." % e})
    raise NotUnderstood(str(last))


# ---------------------------------------------------------------- 2. extract

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {"found": {"type": "boolean"}, "answer": {"type": "string"}, "quote": {"type": "string"}},
    "required": ["found", "answer", "quote"],
}

EXTRACT_PROMPT = """You read one excerpt of the user's own email and answer one question from it.
Use only the excerpt. If it does not contain the answer, reply {"found": false, "answer": "", "quote": ""}.
Otherwise reply {"found": true, "answer": "<the answer, exactly as written>", "quote": "<a passage copied word for word from the excerpt, under 200 characters, that contains the answer>"}.
Never guess. Never complete a number that is cut off or masked."""

CHUNK = 4500
STOPQ = set("what when where which who how is are was were the a an my me of for to in on at do does did "
            "and or from with about this that it its your you our there their".split())
NUMBERISH = re.compile(r"\b(number|no|code|id|confirmation|account|member|membership|reservation|"
                       r"booking|order|tracking|phone|pin|points|zip|postcode)\b", re.I)


def squash(s):
    return " ".join(s.lower().split())


def chunks_of(answer):
    out = []
    for lk in answer.get("lookups", []):
        for t in lk.get("threads", []):
            text = t.get("text")
            if not text:
                continue
            meta = "%s, from %s, subject: %s" % (t.get("date", "?"), t.get("from") or "?", t.get("subject", ""))
            parts, cur = [], ""
            for msg in text.split("\n\n---\n\n"):
                while len(msg) > CHUNK:
                    if cur:
                        parts.append(cur)
                        cur = ""
                    parts.append(msg[:CHUNK])
                    msg = msg[CHUNK - 300:]
                if len(cur) + len(msg) > CHUNK and cur:
                    parts.append(cur)
                    cur = ""
                cur = (cur + "\n\n---\n\n" + msg) if cur else msg
            if cur:
                parts.append(cur)
            for p in parts:
                out.append({"meta": meta, "text": p, "thread": t})
    return out


def score(question, ch):
    words = [w for w in re.findall(r"[a-z0-9]{3,}", question.lower()) if w not in STOPQ]
    low = ch["text"].lower()
    s = sum(min(low.count(w), 3) for w in words)
    if NUMBERISH.search(question) and re.search(r"\d{5,}|\b[A-Z0-9]{6,}\b", ch["text"]):
        s += 3
    return s


def verified(r, text):
    if not isinstance(r, dict) or not r.get("found"):
        return False
    ans, quote = str(r.get("answer") or "").strip(), str(r.get("quote") or "").strip()
    if not ans or not quote or len(quote) > 400:
        return False
    if squash(quote) not in squash(text):
        return False
    if squash(ans) in squash(quote):
        return True
    digits = re.sub(r"\D", "", ans)
    return len(digits) >= 3 and digits in re.sub(r"\D", "", quote)


def extract(cfg, question, answer, limit=6, say=None):
    chunks = chunks_of(answer)
    if not chunks:
        return None, 0, 0
    ranked = sorted(enumerate(chunks), key=lambda x: (-score(question, x[1]), x[0]))[:limit]
    tried = dropped = 0
    for _, ch in ranked:
        tried += 1
        if say:
            say("reading %d of %d: %s" % (tried, len(ranked), ch["meta"][:90]))
        msgs = [{"role": "system", "content": EXTRACT_PROMPT},
                {"role": "user", "content": "Question: %s\n\nEmail (%s):\n%s" % (question, ch["meta"], ch["text"])}]
        try:
            r = chat(cfg, msgs, EXTRACT_SCHEMA, 200)
        except NotUnderstood:
            continue
        if verified(r, ch["text"]):
            return {"answer": r["answer"].strip(), "quote": " ".join(r["quote"].split()),
                    "meta": ch["meta"], "thread_id": ch["thread"].get("id")}, tried, dropped
        if isinstance(r, dict) and r.get("found"):
            dropped += 1  # an answer the mail does not bear out
    return None, tried, dropped


# ---------------------------------------------------------------- settings

def setting_apply(cfg, p):
    """Writes to lockenv.local.cfg (your own settings, not in git)."""
    key, value = p["setting"], setting_value(p["setting"], p["value"])
    if key == "agent_draft_folders":
        draft.allow(cfg, [value])
        return
    cfg = job.local_of(cfg)
    if not os.path.exists(cfg):
        fd = os.open(cfg, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, draft.LOCAL_HEAD.encode())
        os.close(fd)
    with open(cfg) as f:
        lines = f.read().split("\n")
    done = False
    for i, line in enumerate(lines):
        k, sep, _ = line.partition("=")
        if sep and k.strip() == key and not line.lstrip().startswith("#"):
            lines[i] = "%s = %s" % (key, value)
            done = True
    if not done:
        at = len(lines) - 1 if lines and lines[-1] == "" else len(lines)
        lines.insert(at, "%s = %s" % (key, value))
    tmp = cfg + ".new"
    with open(tmp, "w") as f:
        f.write("\n".join(lines))
    os.chmod(tmp, 0o600)
    os.replace(tmp, cfg)


def current(cfg, key):
    got = "(not set)"
    for line in job.cfg_lines(cfg):
        k, sep, v = line.partition("=")
        if sep and k.strip() == key and not line.lstrip().startswith("#"):
            got = v.strip() if key != "agent_draft_folders" or got == "(not set)" else got + ":" + v.strip()
    return got


def list_threads(answer):
    n = 0
    for lk in answer.get("lookups", []):
        if lk.get("error"):
            print("  (%s)" % lk["error"])
        for t in lk.get("threads", []):
            if t.get("same_as_lookup"):
                continue
            n += 1
            print("  %s  %-34s  %s" % (t["date"], (t["from"] or "?")[:34], t["subject"]))
        if lk.get("more_matched"):
            print("  (more matched; raise --max or narrow it to see them)")
    if not n:
        print("  Nothing matched.")
        return 6
    print("  %d thread%s." % (n, "" if n == 1 else "s"))
    return 0


# ---------------------------------------------------------------- command line

def main(argv):
    if not argv:
        sys.stderr.write(__doc__ or "")
        return 2
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "plan":
            json.dump(plan(rest[0], " ".join(rest[1:])), sys.stdout)
        elif cmd == "ping":
            print(ping(rest[0]))
        elif cmd == "extract":
            question = sys.stdin.read(1000).strip()
            with open(rest[1]) as f:
                answer = json.load(f)
            t0 = time.time()
            got, tried, dropped = extract(rest[0], question, answer,
                                          say=lambda m: sys.stderr.write("  " + m + "\n"))
            if not got:
                n = sum(1 for lk in answer.get("lookups", []) for t in lk.get("threads", []) if t.get("text"))
                print("Not found. The local model read %d part%s of %d thread%s and found no answer it "
                      "could show in the mail." % (tried, "" if tried == 1 else "s", n, "" if n == 1 else "s"))
                if dropped:
                    print("(%d answer%s thrown away: the quote was not in the mail.)" % (dropped, "" if dropped == 1 else "s"))
                return 6
            print("\033[1mAnswer: %s\033[0m" % got["answer"])
            print("  In: %s" % got["meta"])
            print("  It says: \"%s\"" % got["quote"][:300])
            print("  (read by the local model in %ds; the quote was checked against the mail. "
                  "Check it before relying on it.)" % (time.time() - t0))
        elif cmd in ("list", "show"):
            with open(rest[0]) as f:
                answer = json.load(f)
            if cmd == "show":
                code = list_threads(answer)
                for lk in answer.get("lookups", []):
                    for t in lk.get("threads", []):
                        if t.get("text"):
                            print("\n\033[1m%s  %s  %s\033[0m\n" % (t["date"], t["from"] or "?", t["subject"]))
                            print(t["text"])
                return code
            return list_threads(answer)
        elif cmd == "setting-show":
            p = json.load(sys.stdin)
            print("  now:   %s = %s" % (p["setting"], current(rest[0], p["setting"])))
            if p["setting"] == "agent_draft_folders":
                print("  after: adds %s" % p["value"])
            else:
                print("  after: %s = %s" % (p["setting"], p["value"]))
        elif cmd == "setting-apply":
            setting_apply(rest[0], json.load(sys.stdin))
        else:
            sys.stderr.write("local.py: unknown command %s\n" % cmd)
            return 2
    except Unavailable as e:
        sys.stderr.write("fingeronit nl: %s\n" % e)
        return 3
    except NotUnderstood as e:
        sys.stderr.write("fingeronit nl: I could not turn that into a fingeronit request: %s\n" % e)
        return 4
    except job.Refused as e:
        sys.stderr.write("fingeronit nl: %s\n" % e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
