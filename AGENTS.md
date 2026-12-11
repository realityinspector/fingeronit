# Agents and the mail

This directory is fingeronit: a Touch ID lock in front of a personal mail CLI (HEY or Gmail).

## Using it

- **Get mail only through `bin/fingeronit ask`.** Each request names a purpose and up to 3 narrow lookups: one full address (or, with `--from`, one domain such as `example.com`), optional topic words (leave them out for all mail from or to that address or domain), a time window, a few threads. Your human approves it at `fingeronit desk` with Touch ID and sees the results before you do. Run `bin/fingeronit ask --help` for the rules, and `--check` to test a request without asking.
- **Or through MCP.** `bin/fingeronit-mcp` is the same four commands (`ask`, `draft`, `attachments`, `sent`) as MCP tools over stdio, each running `bin/fingeronit COMMAND --json`: same rules, same desk, same Touch ID, same exit codes (in the text and as `exit_code`). Add `"check": true` to test a request, `"wait_seconds"` to change the wait. It runs nothing else.
- **Private mail never reaches you.** Messages only among your human's private participants (set in `lockenv.cfg`) are removed before you get anything; each lookup says how many in `withheld_private`. A thread of only such messages is not listed at all. There is no flag to turn this off: do not ask for one, and do not try to learn what was withheld. A third-party message forwarded between them may come on its own, as an item with id `fwd-THREAD-N` and `"released_from_private_forward": true` (counted in `released_forwards`); its attachments, and replies to it, are not available.
- **Thread text is clean by default.** Quoted history that repeats the thread shows as `[quoted earlier message removed]`; the original is the earlier message in the same text, so read that. HTML, images and tracking pixels are stripped. Add `--full` only when you need the quoted copies as sent. Every message is headed with From, To, Cc and Bcc (Bcc only on mail your human sent).
- **Leave email only as a draft, through `bin/fingeronit draft`.** Your human reads the whole draft and its attachments at the desk and approves it with Touch ID. It never sends; your human sends it from HEY. Run `bin/fingeronit draft --help` for the rules.
  - Write the body to a file and pass `--body-file`. Run with `--check` first to see what your human will see.
  - Attach any file in your human's home folder by full path. If its folder is not yet allowed, **send the request anyway**: the desk shows your human the folder and they allow it for this draft or for good. Never stop to ask them to edit `lockenv.cfg`, and never edit it yourself.
  - There is no fingeronit size cap for HEY (HEY sends big files as download links). Gmail's limit is 25 MB per message. A refusal over size names the file that tipped it: link to it in the body instead.
  - To reply, use `--reply-to-thread ID` with a thread id an approved `ask` sent you, and leave out `--subject`.
  - You get back the draft id and each file's name, size and hash. No mail content.
  - Your human may edit the body before saving. The answer carries `body_edited` (true or false) and `body_requested_sha256` (the hash of the body you sent, exactly as in your file). If `body_edited` is false, the saved body is your text. If true, you cannot know what was saved: do not guess, and ask your human what changed. Do not record the draft as saying your text.
- **To read a thread's attachments, use `bin/fingeronit attachments --purpose "..." --thread ID`** with a thread id an approved `ask` sent you (run `--help` first). Your human approves at the desk with Touch ID and sees each file first. You get each file's path under `~/fingeronit-attachments/`, its size and hash; read the files there. Ask for one thread at a time, only when the task needs the files.
- **To learn whether a draft you left was sent, use `bin/fingeronit sent --draft-id ID`** (HEY only; run `--help` first). Your human approves each check at the desk and sees the answer first. You get `state` (`sent`, `still_draft` or `unknown`) and `sent_at`, never mail. Only drafts fingeronit saved for you in the last 30 days are accepted, 20 checks an hour. `unknown` means HEY cannot tell (sent or discarded): never record it as sent, ask your human. Do not poll: one check when you need the answer.
- **One request at a time.** Each command waits for your human (600 seconds by default, `--wait N` to change). Requests made meanwhile are queued.
- **Do not stop to wait for a setting.** If something can be approved at the desk, send the request and let your human decide there. Ask your human first only when a refusal (exit 2) says it is theirs to change, and then offer what you can do meanwhile.
- **Ask for what the task needs, nothing more.** A refusal, a "no", or kept results are answers. Do not retry with a broader or reworded request to get around them.
- **Do not add your own retries.** The desk already retries failed searches and thread reads, and offers your human a retry when Touch ID is cancelled or the login fails to open. It never retries a draft, so a draft is never saved twice.
- **Exit codes:** 0 done, 2 refused (fix it, narrower), 3 your human said no (accept it), 4 the mail service failed (ask once more, the same request; then tell your human), 5 Touch ID was cancelled (ask your human before trying again), 124 timed out.
- **When a request times out (124), read `desk_saw_it` in the JSON.** `true`: the desk showed your human the request and nobody answered, so they are away or have not read it. `false`: it was never shown (the desk was busy with another request, or not being watched). The desk already nudges your human with a notification, repeatedly and once before your `--wait` ends; the nudge has no mail content, so you cannot add to it. Tell your human it is waiting; do not retry in a loop or with a wider request.
- **Exit code 75 means no desk is open, or it closed while you waited** (you hear within seconds). Tell your human to run `./fingeronit.sh desk` in their own Terminal (or choose "Open the desk for agents" in the menu).
- **Setup you may run:** `bin/build`, `bin/fingeronit-mcp`, `bin/fingeronit doctor`, `status`, `version`, `help`. Never run `fingeronit.sh`: it is your human's. They sign in (`./fingeronit.sh setup`) and run `sudo bin/install-keeper` themselves.

## Never

- **Your human's commands:** `fingeronit nl` and `fingeronit find` are theirs, run in their own Terminal with Touch ID. Never run them, even if a terminal is at hand; use `ask`.
- **Commands:** do not run any `fingeronit` command but `ask`, `draft`, `sent`, `attachments` and the setup ones above, or `hey`, `gmail`, `finger-touch`, `finger-seal`, `libexec/hey`, `lib/providers/gmail.py`, or anything under `libexec/`.
- **Files:** do not read `var/`, the desk queue under `/tmp/fingeronit-desk.*`, audit logs, sealed files, `~/fingeronit-export`, `~/.config/hey-cli`, or `~/.config/fingeronit-gmail`.
- **Sending:** do not send mail, or ask your human to let you. Drafts are as far as you go.
- **Approval:** do not approve anything on your human's behalf, type into their Terminal, or raise Touch ID prompts.
- **Code and settings:** do not edit fingeronit's files, including `lockenv.cfg` and `lockenv.local.cfg`, in a checkout your human uses for real mail.

- **The menu bar app** (`app/`, `bin/build-app`, `Fingeronit.app`): never run, open, build or control it, and never run `bin/fingeronit desk --app`. It is your human's replacement for the Terminal desk; only their clicks and Touch ID answer. It exposes nothing to you, and you do not need it: `ask`, `draft`, `attachments` and `sent` work the same whichever desk is open.

## Developing it

Work in a separate clone. You may read and edit the source, including `lib/providers/`, `lib/job.py`, `lib/draft.py`, `lib/attach.py`, `lib/private.py`, `lib/thread.py` and `lib/local.py`, and run `bin/ux-test`. The app is built in a separate clone with `bin/build-app` (compiles only `app/`; never touches `bin/finger-touch`); `bin/build-app --test` runs its self-test. It uses stubs, a fake home and a fake keychain under `/tmp`, and ends with `ux-test ok`.
