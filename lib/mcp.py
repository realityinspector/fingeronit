"""fingeronit as an MCP server (stdio), for agents that speak MCP.

Four tools, one per agent command: ask, draft, attachments, sent. Each call
runs `bin/fingeronit COMMAND --json` with the request on stdin, exactly as an
agent would from a shell, so every rule, refusal, the desk, Touch ID and the
private filter apply unchanged. This file adds no way in: it cannot run any
other command, and it holds no mail, keys or settings.

Standard library only. Newline-delimited JSON-RPC 2.0 on stdin and stdout.
Run it as bin/fingeronit-mcp.
"""

import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
# FINGERONIT_MCP_BIN is for tests/test_mcp.py: whoever starts this server
# already runs as you, so it opens nothing they could not run themselves.
FO = os.environ.get("FINGERONIT_MCP_BIN") or os.path.join(os.path.dirname(HERE), "bin", "fingeronit")
VERSION = "1"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_WAIT = 600
MAX_WAIT = 3600

EXITS = {
    0: "done",
    2: "refused: fix the request (narrower), do not retry it as is",
    3: "your human said no, or kept the results: accept it",
    4: "the mail service failed: ask once more with the same request, then tell your human",
    5: "Touch ID was cancelled: ask your human before trying again",
    6: "refused",
    75: "no desk is open: tell your human to run ./fingeronit.sh desk in their own Terminal",
    124: "timed out: read desk_saw_it, tell your human it is waiting; do not retry in a loop",
}

COMMON = {
    "check": {"type": "boolean",
              "description": "Only check the request and return what your human would read. Nothing is asked."},
    "wait_seconds": {"type": "integer", "minimum": 1, "maximum": MAX_WAIT,
                     "description": "How long to wait for your human at the desk (default 600)."},
}


def schema(props, required):
    p = dict(props)
    p.update(COMMON)
    return {"type": "object", "properties": p, "required": required, "additionalProperties": False}


LOOKUP = {
    "type": "object",
    "description": "One narrow lookup: exactly one of from or to.",
    "properties": {
        "from": {"type": "string", "description": "Mail this full address sent, or one domain (example.com)."},
        "to": {"type": "string", "description": "Mail sent to this full address."},
        "about": {"type": "array", "items": {"type": "string"}, "maxItems": 6,
                  "description": "Optional topic words. Leave out for all mail from or to the address."},
        "days": {"type": "integer", "minimum": 1, "description": "Time window in days (90 at most by default)."},
        "max": {"type": "integer", "minimum": 1, "description": "Threads to return (default 3, 5 at most by default)."},
        "want": {"type": "string", "enum": ["list", "read"],
                 "description": "list: date, sender, subject. read: also the text."},
        "keep": {"type": "string", "enum": ["newest", "oldest"],
                 "description": "Which end of a long thread to keep (default newest)."},
    },
    "required": ["days"],
}

TOOLS = [
    {"name": "ask", "command": "ask",
     "description": "Ask your human for up to 3 narrow mail lookups. They approve at their desk with Touch ID and see "
                    "the results first. Messages only among their private participants are never sent "
                    "(withheld_private counts them). Same rules as `bin/fingeronit ask --help`.",
     "inputSchema": schema({
         "purpose": {"type": "string", "description": "One honest sentence. Your human reads it first."},
         "lookups": {"type": "array", "items": LOOKUP, "minItems": 1, "maxItems": 3},
         "chars": {"type": "integer", "minimum": 1, "description": "Text budget for the whole request (default 20000)."},
         "clean": {"type": "boolean", "description": "false keeps quoted copies and raw text (like --full)."},
     }, ["purpose", "lookups"])},
    {"name": "draft", "command": "draft",
     "description": "Leave an email in your human's HEY drafts. It never sends. They read all of it at the desk and "
                    "approve with Touch ID. Same rules as `bin/fingeronit draft --help`.",
     "inputSchema": schema({
         "purpose": {"type": "string"},
         "to": {"type": "array", "items": {"type": "string"}, "minItems": 1},
         "cc": {"type": "array", "items": {"type": "string"}},
         "subject": {"type": "string", "description": "Leave out with reply_to_thread."},
         "body": {"type": "string", "description": "Plain text or Markdown."},
         "attach": {"type": "array", "items": {"type": "string"},
                    "description": "Full paths in your human's home folder."},
         "reply_to_thread": {"type": "string", "description": "A thread id an approved ask sent you."},
     }, ["purpose", "to", "body"])},
    {"name": "attachments", "command": "attachments",
     "description": "Ask for the attachments of one thread an approved ask sent you. Your human approves and sees "
                    "each file first. You get paths under ~/fingeronit-attachments/.",
     "inputSchema": schema({
         "purpose": {"type": "string"},
         "thread": {"type": "string"},
     }, ["purpose", "thread"])},
    {"name": "sent", "command": "sent",
     "description": "Ask whether a draft fingeronit saved for you was sent (HEY only). Answers sent, still_draft or "
                    "unknown; never record unknown as sent. One check when you need it, do not poll.",
     "inputSchema": schema({
         "draft_id": {"type": "string"},
     }, ["draft_id"])},
]
BY_NAME = {t["name"]: t for t in TOOLS}

_out = threading.Lock()
CALLS = []


def send(msg):
    line = json.dumps(msg, separators=(",", ":"))
    with _out:
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            # The client went away. Nobody is left to answer; the desk tells the
            # human the agent stopped waiting.
            os._exit(0)


def reply(rid, result=None, error=None):
    m = {"jsonrpc": "2.0", "id": rid}
    if error is not None:
        m["error"] = error
    else:
        m["result"] = result
    send(m)


def argv_for(tool, args):
    """The command line and stdin for one call. Only the four commands, only these flags."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    req = dict(args)
    check = req.pop("check", False)
    wait = req.pop("wait_seconds", DEFAULT_WAIT)
    if not isinstance(check, bool):
        raise ValueError("check must be true or false")
    if isinstance(wait, bool) or not isinstance(wait, int) or not 1 <= wait <= MAX_WAIT:
        raise ValueError("wait_seconds must be 1 to %d" % MAX_WAIT)
    argv = [FO, tool["command"], "--json"]
    if check:
        argv.append("--check")
    else:
        argv += ["--wait", str(wait)]
    return argv, json.dumps(req), wait


def call(tool, args, progress=None):
    argv, stdin, wait = argv_for(tool, args)
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=True)
    done = threading.Event()

    def beat():
        # Keep a client that times out quiet calls informed while your human decides.
        n = 0
        while not done.wait(15):
            n += 1
            if progress is not None:
                send({"jsonrpc": "2.0", "method": "notifications/progress",
                      "params": {"progressToken": progress, "progress": n,
                                 "message": "waiting for your human at the desk"}})

    threading.Thread(target=beat, daemon=True).start()
    try:
        out, err = p.communicate(input=stdin.encode(), timeout=wait + 120)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
    finally:
        done.set()
    code = p.returncode
    text = out.decode("utf-8", "replace").strip()
    if not text:
        text = err.decode("utf-8", "replace").strip()[-2000:]
    meaning = EXITS.get(code, "failed")
    result = {"content": [{"type": "text", "text": "exit %s (%s)\n%s" % (code, meaning, text)}],
              "isError": code != 0}
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            data = dict(data)
            data["exit_code"] = code
            result["structuredContent"] = data
    except ValueError:
        pass
    return result


def handle(msg):
    method = msg.get("method")
    rid = msg.get("id")
    params = msg.get("params") or {}
    if rid is None:
        return  # a notification: initialized, cancelled. Nothing to answer.
    if method == "initialize":
        asked = params.get("protocolVersion")
        reply(rid, {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "fingeronit", "version": VERSION},
                    "instructions": "Mail through your human's fingeronit desk. Every call waits for them to approve "
                                    "with Touch ID. Ask for what the task needs, nothing more; a refusal or a no is an "
                                    "answer, not something to retry around."})
    elif method == "ping":
        reply(rid, {})
    elif method == "tools/list":
        reply(rid, {"tools": [{k: t[k] for k in ("name", "description", "inputSchema")} for t in TOOLS]})
    elif method == "tools/call":
        tool = BY_NAME.get(params.get("name"))
        if tool is None:
            reply(rid, error={"code": -32602, "message": "unknown tool %r" % params.get("name")})
            return
        progress = (params.get("_meta") or {}).get("progressToken")

        def run():
            try:
                reply(rid, call(tool, params.get("arguments") or {}, progress))
            except ValueError as e:
                reply(rid, {"content": [{"type": "text", "text": "exit 2 (refused)\n%s" % e}], "isError": True})
            except OSError as e:
                reply(rid, {"content": [{"type": "text", "text": "fingeronit could not run: %s" % e}],
                            "isError": True})
        t = threading.Thread(target=run, daemon=True)
        CALLS.append(t)
        t.start()
    else:
        reply(rid, error={"code": -32601, "message": "unknown method %r" % method})


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "not JSON"}})
            continue
        if isinstance(msg, dict):
            handle(msg)
    # stdin closed: calls still waiting on the desk finish and answer (each ends
    # by its own wait_seconds), so a request your human approves is not lost.
    for t in CALLS:
        t.join(MAX_WAIT + 180)


if __name__ == "__main__":
    main()
