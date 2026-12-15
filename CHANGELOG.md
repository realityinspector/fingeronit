# Changelog

## 0.12.1 (2026-12-14)

- Agent drafts: the default limit is now 12 an hour (was 5). The ceiling stays 20; `agent_drafts_per_hour` in `lockenv.local.cfg` still lowers it.

## 0.12.0 (2026-12-11)

- **Menu bar app.** `app/` and `bin/build-app` (`--test` runs the tests): a macOS menu bar app that replaces the Terminal window holding the desk. It runs the existing desk, `bash bin/fingeronit desk --app`, inside a pseudo-terminal and answers with the keys you would type, so every rule, Touch ID and the private filter are unchanged. A panel per request (the Touch ID code, then what would go to the agent: Approve / Deny, Send / Keep, drafts Save / Save and always allow / Deny), lazy-trusted from the menu or the panel (always behind the desk's Touch ID gate), Settings (instance, lazy hours, start at login, private participants, Check setup, Set up Gmail, version). No socket, URL scheme or AppleScript surface. It never touches the keychain, `var/` or the seal, and `bin/build-app` never rebuilds `bin/finger-touch`.
- **`desk --app`.** One more line per step, prefixed with 0x1e, then JSON: `ready`, `waiting`, `request`, `prompt`, `touch_code`, `review`, `result`, `lazy`, `closed` (table in the README). Without `--app` the desk's output is unchanged. In app mode only, `lN` at the approve question turns lazy-trusted on for N hours (Touch ID first) and approves that request.
- Tests: the event protocol, lazy through keys and from the panel, expiry, and no events without `--app`, in `bin/ux-test`.

## 0.11.0 (2026-12-11)

- **`./fingeronit.sh onboard`: Gmail setup in the browser.** A one-time page on 127.0.0.1 (random port, secret path, Host and header checked, closes itself) walks through Apple's command line tools, the build, making your own Google key (a link to each Google Cloud page, in order), dropping the downloaded key file in, your private people (written to `lockenv.local.cfg`, mode 600), then sign-in. Sign-in and the seal run in the Terminal that started it, with Google's page and Touch ID as before; the key file's temp copy is overwritten and removed after. Ends with doctor's checks and a button that opens the desk. Standard library only.

## 0.10.1 (2026-12-05)

- `fingeronit-mcp`: a call still waiting at the desk when the client closes stdin now finishes and answers, instead of being dropped after 5 seconds (a request you approved could have gone nowhere).

## 0.10.0 (2026-12-05)

- **MCP server.** `bin/fingeronit-mcp` offers `ask`, `draft`, `attachments` and `sent` as MCP tools over stdio, for agents that speak MCP. Each call runs `bin/fingeronit COMMAND --json` with the request on stdin, so every rule, the desk, Touch ID and the private filter apply unchanged; it can run no other command. `check` and `wait_seconds` map to `--check` and `--wait`; the exit code comes back in the text and as `exit_code`, with what it means. Progress notifications every 15 seconds while your human decides. Standard library only.
- Tests: a forward from another sender or domain is not released by a lookup for this one.

## 0.9.3 (2026-12-04)

- **Turning on lazy-trusted mode takes Touch ID**, whether by `desk --lazy` or by typing `LAZY` at the desk. The prompt names the hours. Cancelled, the desk stays in its usual mode (audited `lazy-refused`). It uses the installed `finger-touch` as it is (a Touch ID check on an account that never holds a key), so nothing is rebuilt and the seal key is untouched. Turning it off needs no Touch ID.

## 0.9.2 (2026-12-04)

- **Forwards between your private participants.** A third-party message forwarded inside a private message (Gmail, Apple/HEY and Outlook forward formats) is released on its own when its own From, To, Cc and Date read cleanly and name someone outside the set. It goes to the agent as its own item (`fwd-THREAD-N`, `"released_from_private_forward": true`) with its own headers, date, subject and text, never the forwarder's note or the wrapper's headers. It is matched, dated and given its `--chars` share by its own headers and text. `withheld_private` still counts the wrapper; each lookup adds `released_forwards`. Unreadable headers, blocks only among the set, and private quotes inside a block stay withheld; a nested private forward is cut out. The desk names each released message and offers `f` to send the rest without them. `release_private_forwards = false` in `lockenv.cfg` or `lockenv.local.cfg` restores 0.8.0 behaviour; no agent flag or field sets it. `doctor` says which way it is set.
- A domain or address lookup now also screens threads whose own senders do not match (a forward), and sends only what is released from them.
- Not covered: message/rfc822 attachments, quoted (`>`) forwards, and a released message's attachments.

## 0.9.1 (2026-12-04)

- **Lazy-trusted from the command line, or by typing LAZY.** `fingeronit desk --lazy 8` (or `./fingeronit.sh desk --lazy 8`) opens the desk in lazy-trusted mode for 8 hours; `--lazy` alone asks for the hours; outside 1 to 24 is refused. At a running desk, typing `LAZY` (or just `l`) turns it on, and the waiting line says so. The audit log records where it was turned on (`from=start` or `from=desk`).

## 0.9.0 (2026-12-04)

- **Lazy-trusted mode.** Press `l` at the desk and choose 1 to 24 hours. Agent requests then go straight to Touch ID with no `y`, and what they get goes straight to the agent with no second `y`. The Touch ID prompt carries a summary of the action (lookups, draft recipients and subject, attachments thread, sent check), built from the request's checked fields and never from the agent's purpose text. Keep sealed is a no (exit 3); failures are not retried. It falls back to the usual two questions by itself when the time runs out, when you press `l` again, or when the desk closes. It is kept only in the desk's memory. The private filter is unchanged. A draft from a folder not yet allowed is allowed for that draft only. Audited as `lazy-on`, `lazy=1` and `lazy-off`.

## 0.8.0 (2026-12-03)

- **Private participants.** Messages whose From, To, Cc and Bcc are all in one private set (`private_participants`, `private_set.NAME` in `lockenv.cfg` or `lockenv.local.cfg`) never reach an agent. The desk screens every message of every matching thread before anything is listed, counted toward `--max` or `more_matched`, or given a share of `--chars`. Mixed threads keep their other messages; a thread with none left is dropped whole. Quotes of private messages are removed from clean text, and with `--full` the quoting message is withheld. Missing or unreadable headers are withheld. Agents get only `"withheld_private": N` per lookup; you see each withheld message's sender, subject and date at the desk.
- `attachments` brings only the files of kept messages, and refuses a thread of only private messages with the same words as a thread never sent. `sent` ignores private messages as evidence.
- `doctor` lists the active private sets, and fails when none is set. With none set, the desk refuses agent requests (fail closed). No address is built into the code; put yours in `lockenv.local.cfg`.
- `export --respect-private` applies the same filter to your own export (opt in).
- List-only lookups now read each candidate thread, to screen it.
