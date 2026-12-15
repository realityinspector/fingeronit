# fingeronit

**You have to put your finger on it (Touch ID, or your Mac password) before an agent, or anything else, can do an email action.** A lock for macOS in front of mail CLIs: Basecamp's [HEY CLI](https://www.hey.com/agents/) (`hey`) and Gmail (`gmail`).

Mail CLIs are great at handing your mail to agents. fingeronit is for the times you want them to hand your mail only to *you*. Your login stays encrypted on disk and opens only after Touch ID, in your own terminal, for one command or session at a time. Each sign-in ("instance") belongs to one provider, `hey` or `gmail`.

![How fingeronit locks a mail CLI: your terminal asks, Touch ID releases a key, the sealed login opens into a keeper that runs hey or gmail for your terminal only, and an agent running as you reaches neither.](docs/fingeronit.svg)

> fingeronit is an independent project. It is not made or endorsed by Basecamp, HEY or Google.

## Why

On a Mac, a mail CLI keeps your login where any program running as you can usually use it with no prompt. That includes coding agents, scripts, and anything you installed last week. fingeronit closes that gap:

- **Sealed at rest.** The login is AES-GCM encrypted in `var/instances/<name>/sealed.box`. The key sits in your login keychain, and only fingeronit's signed `finger-touch` helper can read it.
- **Touch ID per unlock.** Every export, command or session asks for your fingerprint, and the prompt says what is being run.
- **Terminal only.** A pipe, or a shell with no terminal, is refused.
- **Out of your user's reach while open** (optional, one `sudo`). A hidden `_fingeronit` user holds the open login, and runs `hey` or `gmail` only for the terminal that opened it.
- **Shuts itself.** 20 minutes with no keys pressed and the door closes and reseals.
- **Agents ask, you approve.** An agent can request one narrow lookup with `fingeronit ask`. You see the purpose in `fingeronit desk`, approve it with Touch ID, and see the results before the agent gets them.
- **Agents draft, you send.** An agent can leave a draft in HEY with `fingeronit draft`. You read all of it first, and only you can send it.

## Quick start

You need macOS on Apple silicon and the Xcode command line tools (`xcode-select --install`). The Gmail provider (`lib/providers/gmail.py`) runs on the system `/usr/bin/python3`.

```sh
git clone https://github.com/realityinspector/fingeronit.git
cd fingeronit
./fingeronit.sh setup      # build once, sign in once (HEY or Gmail), check the local model
./fingeronit.sh            # the menu
sudo bin/install-keeper    # optional, recommended: move the open login out of your user's reach
```

**`./fingeronit.sh` is the one script to start from.** It sets up whatever is missing first:

| You type | What happens |
| --- | --- |
| `./fingeronit.sh` | Builds if needed, then the menu. |
| `./fingeronit.sh desk` | Builds and signs in if needed, then the desk for agents. Add `--lazy 8` for lazy-trusted mode (Touch ID only) for 8 hours. |
| `./fingeronit.sh "find my Hyatt rewards number"` | Plain language, through a model on this Mac (`fingeronit nl`). |
| `./fingeronit.sh setup` | Build, sign in, and check the local model, each only if needed. |
| `./fingeronit.sh COMMAND ...` | Any fingeronit command, such as `doctor`, `status` or `export --from ADDR`. |

The menu has everything too: export, browse, run, session, ask in plain words, and the desk for agents. `bin/fingeronit` is the same tool without the setup step, and what agents call.

Optional: `source bin/activate` puts `fingeronit` on your `PATH` from anywhere, and makes a bare `hey` refuse. It unlocks nothing.

### Providers

| Provider | Command | Config dir (inside the sealed login) | Notes |
| --- | --- | --- | --- |
| `hey` (default) | `libexec/hey`, the pinned HEY CLI | `hey-cli` | Has HEY's contact thread lists and full-screen view. |
| `gmail` | `/usr/bin/python3 -I lib/providers/gmail.py` | `fingeronit-gmail` | Search, read, attachments and drafts only. No contact lists, no full-screen view. |

`fingeronit login [--provider hey|gmail] [NAME]` signs one in. The choice is saved as `var/instances/<name>/provider` (no file means `hey`), and shown in the menu and in `fingeronit status`. The provider table lives in one place in `bin/fingeronit`, and is mirrored in `lib/keeper`.

**Gmail setup, the easy way:** run `./fingeronit.sh onboard` in Terminal. A page opens in your browser and walks through it step by step: Apple's tools, getting fingeronit ready, making your Google key (with a link to each Google page), your private people, then Google sign-in and Touch ID. It runs only on this Mac (127.0.0.1, a secret one-time address), sees no mail, and closes when you are done.

**Gmail setup, by hand:** Google does not let apps share one login, so you make your own free OAuth client (a "Desktop app", about five minutes) and hand its JSON file to `fingeronit login --provider gmail --client FILE` (or answer the question it asks). [docs/gmail.md](docs/gmail.md) walks through it. The Gmail provider asks Google only for `gmail.readonly`: it can read, never send, change or delete.

Through the keeper, `gmail` may do only: `search`, `thread read`, `attachment list`, `attachment save`, `draft list`, `draft show`, `auth status`, `version`, and `help`. Everything else is refused.

## Using it

`./fingeronit` opens a one-screen menu. The top line says where things stand: locked, open in this session, busy in another terminal, or left open by a crash. Arrows or `j`/`k` move, enter or a number picks, `?` is help, `r` refreshes, `q` quits.

| Menu choice | What it does |
| --- | --- |
| **Sign in** | Asks `Provider [1 HEY, 2 Gmail]`, signs in in your browser, then seals the login. |
| **Export mail** | Five questions (address, which mail, days, file type, folder), then you tick threads. Writes one markdown and/or PDF file, with attachments. |
| **Browse mail** | HEY only: HEY's own full-screen view. Quitting it shuts the door. |
| **Run a hey (or gmail) command** | One command, like `box list` for HEY, then shut. |
| **Open a shell session** | `hey` (or `gmail`) works until you `exit`. Inside it, `fingeronit` opens that session's menu with no second fingerprint. |
| **Remove an older HEY CLI login** | Shown when an older, unprotected HEY CLI login is on this Mac. |
| **Switch instance / Destroy / Check this box / Help** | A second sign-in, shredding one, `doctor`, and the help page. |

### Exports

- **Which mail.** `1` is mail from the address. `2` is everything to and from it: their mail, mail you sent them, any thread that names the address, and your drafts to them (marked `[draft]`, with To, Cc, Bcc and body).
- **Complete, not just search hits.** With HEY, fingeronit joins HEY's search with the contact's own thread list, because search alone can miss most threads. Gmail has no such list, so it uses search only. Each thread appears once.
- **Every message shows From, To, Cc and Bcc** (Bcc is known only for mail you sent).
- **Clean by default.** Each reply's quoted copy of earlier messages in the same thread becomes `[quoted earlier message removed]`, and HTML, images, tracking pixels and invisible characters are stripped, the way bleach strips them. A quote of mail that is not in the thread is kept. `--full` keeps everything as it came.
- **Attachments** are saved beside the file. The same file attached twice is saved once, and a different file with the same name becomes `name (2).ext`.
- **`--respect-private`** leaves out messages only among your private participants, the way agents get mail (below): a thread of only such messages is left out whole, and so are the attachments of private messages. Off by default: an export is yours.
- **Temporary by default.** Exports go to `~/fingeronit-export` (not synced by iCloud), and are deleted when fingeronit closes. First fingeronit lists what is there and asks you to move out what you want to keep: `o` opens Finder, `d` deletes. Ctrl-C does not skip that question. A folder you pick yourself with `--to` is left alone.
- **If the terminal dies.** Closing the window, Terminal crashing, or the idle timer deletes the exports with no question, and reseals any open door. A fingeronit killed outright (`kill -9`, power loss) cannot clean up, so the next fingeronit you start sees exports whose owner is gone, says so, and deletes them when it closes. Exports owned by a fingeronit still running in another terminal are left to that one. A dropped network only marks the threads it could not read; the door still reseals, because that needs no network.

### Commands

| Command | What it does |
| --- | --- |
| `fingeronit` | The menu. |
| `fingeronit export --from ADDR [--from ADDR2] [--days N \| --all-time] [--md \| --pdf \| --both] [--full] [--to DIR] [--open] [--respect-private]` | Export mail from one or more senders, no questions. `--respect-private` leaves out messages only among your private participants. |
| `fingeronit export --with ADDR ...` | The same, for everything to and from the address, drafts included. |
| `fingeronit run -- box list` | One provider command, then shut. |
| `fingeronit session` | A shell where `hey` (or `gmail`) works until `exit`. |
| `fingeronit status` | Provider, seal, door and keeper state. Never unlocks. |
| `fingeronit doctor` | Checks the hey binary's checksum, the flags fingeronit relies on in each provider, and tools. Lists your private participants, and fails when none are set. Skips Gmail with a clear line if `lib/providers/gmail.py` is missing. Never unlocks. Run it after HEY or gmail.py changes. |
| `fingeronit login [--provider hey\|gmail] [--client FILE] [NAME]` | Sign in. The default instance is `temp`, the default provider `hey`. `--client` is your Google OAuth client file, for Gmail. |
| `fingeronit nl "find my Hyatt rewards number"` | Plain language, through a model on this Mac (Ollama). You see the exact command and say yes; a search needs Touch ID; an answer must be quoted from the mail. See [docs/local.md](docs/local.md). |
| `fingeronit find --sender WHO [--about WORDS] [--read]` | Your own search, by address, domain or name, with Touch ID. `--help` lists the flags. |
| `fingeronit desk [--lazy [HOURS]] [NAME]` | Lets agents ask. You approve each request with Touch ID, then choose whether its results go to the agent. |
| `fingeronit ask ...` | For agents: one narrow lookup, waiting on your approval. Messages only among your private participants are never sent. `--help` lists the rules. |
| `fingeronit draft ...` | For agents: one HEY draft, with attachments, waiting on your approval. It never sends. |
| `fingeronit attachments --thread ID` | For agents: the attachments of a thread an approved ask sent them. Waits on your approval; you see each file before it goes. |
| `fingeronit sent --draft-id ID` | For agents: was a draft fingeronit saved later sent? Waits on your approval; returns a state and a time, no mail. |
| `fingeronit seal-live` | Puts a crashed session's login back in the seal. If that login can no longer be sealed (a reseal cut short damaged its key), it throws the open copy away and leaves your seal as it was. |
| `fingeronit clean` | Shreds scratch that an abandoned session left behind. This also happens on its own at start. |
| `fingeronit clean-old` | HEY only: removes an older HEY CLI login (`~/.config/hey-cli` and the keychain item `hey`) after you type REMOVE. |
| `fingeronit destroy [--all]` | Shreds a seal and its key, or everything. |
| `fingeronit version` | The version. |

For HEY, `fingeronit run` and `fingeronit session` refuse `setup`, skills, `mcp`, `config`, every `auth` command but `auth status`, `--base-url`, and `-v`, wherever global flags put them in the command line. For Gmail they allow only the short list above.

## The keeper (one sudo, recommended)

```sh
sudo bin/install-keeper            # install or update
sudo bin/install-keeper --remove   # take it all back out
```

Without the keeper, an open door is a folder your user owns, so your other programs could read it while it is open. With it:

- a hidden macOS user, `_fingeronit`, holds the open login in `/private/var/fingeronit`, which only that user can read;
- one sudoers rule (`/etc/sudoers.d/fingeronit`) lets you run the keeper as `_fingeronit`, and nothing else;
- the keeper runs `hey` (or `gmail.py`) only for the fingeronit that opened the door, which proves itself with a random ticket, from the same terminal;
- anything else running as you can ask the door to close, and nothing more.

Files go to `/usr/local/libexec/fingeronit` (root-owned): the keeper, `hey`, `seal`, and `gmail.py` when `lib/providers/gmail.py` exists. The installer checks the HEY binary against its checksum, has `visudo` check the rule before adding it, and ends with a self-test. Run it again after updating HEY, gmail.py or fingeronit. It runs a script from your own checkout as root, so read it first, and keep the checkout writable only by you.

## Ask in plain language

```sh
fingeronit nl "find all the emails from Hyatt"
fingeronit nl "what's my Hyatt Global Rewards number"
fingeronit nl "close the session after 10 idle minutes"
```

- **A model on this Mac** ([Ollama](https://ollama.com), `gemma4:12b-it-qat` by default) turns your sentence into a fingeronit command.
- **You see the exact command first** and say yes. A search still needs Touch ID.
- **For a question,** the model reads the threads it found and answers only with a quote that fingeronit checks is really in the mail.
- **It only reads mail and changes fingeronit's settings.** It cannot send, reply, delete or move mail.
- **Mail text never leaves the Mac:** `local_url` must point at this machine.
- **It is not quick on a 16 GB M1.** A list takes about a minute; a question takes 2 to 6 minutes, because each part of mail read takes about a minute. `granite4.2:8b` is faster and a little less accurate.

Setup, model choice, and what each failure means: [docs/local.md](docs/local.md). The same search without a model: `fingeronit find --help`.

## Let an agent use it

Point an agent at this repo and say "set it up and use it". The agent can build it, check it, and ask for mail. It can never open the door itself.

1. **The agent sets up:** `bin/build`, then `bin/fingeronit doctor`.
2. **You run one command:** `./fingeronit.sh desk` in your own Terminal, or choose "Open the desk for agents" in the menu. It builds fingeronit if needed, signs you in the first time (HEY or Gmail), then opens the desk. Keep that window open while the agent works. Optionally run `sudo bin/install-keeper` too.
3. **The agent asks:**

   ```sh
   bin/fingeronit ask --purpose "Find the invoice Acme sent for order 4471" \
     --from billing@acme.example --about "invoice 4471" --days 30 --max 2 --read
   ```

4. **You decide, twice.** The desk shows the purpose and each lookup in plain words. `y` raises Touch ID with a four-letter code that the desk also shows. The door opens for that request alone, runs only its searches, and shuts. Then you see each thread's date, sender and subject, and choose whether it goes to the agent.
   **Lazy-trusted mode.** Start the desk with `./fingeronit.sh desk --lazy 8` (or `--lazy` alone to be asked the hours), or type `LAZY` (or just `l`) at a running desk and give a number of hours (1 to 24). Turning it on takes Touch ID (the prompt says "Turn on lazy-trusted for 8h"); cancel it and the desk stays as it was. Turning it off takes nothing. Until then, each agent request skips both `y` questions: the desk raises Touch ID straight away, and the prompt itself says what goes to the agent ("Send agent now: from bryan@example.com about plans, 30d, 3 with text"; drafts, attachments and sent checks say theirs). What the request gets goes straight to the agent; the desk still prints it. Keep sealed on the prompt is a no (the agent gets exit 3). The private filter still applies, a draft from a folder not yet allowed is allowed for that draft only, and nothing is retried. It ends by itself when the time is up, when you press `l` again, or when the desk closes; it lives only in the desk's memory, so no file or agent can turn it on. The audit log records it (`lazy-on`, `lazy=1`, `lazy-off`). Trade-off: you stop checking the four-letter code against the desk, so only the prompt's words tell you it is this desk's.
5. **The agent gets JSON:** each thread's id, date, sender and subject, plus text with `--read`. Attachments are not included; the agent asks for them separately (below).

**Private participants.** Messages only among your private participants are never sent to agents. Name them in `lockenv.local.cfg` (not in git):

```
private_participants = you@example.com, partner@example.com
private_set.family = you@example.com, sibling@example.com
```

- **What is private.** A message is private when every address in its From, To, Cc and Bcc is in one set. You and your partner alone: private. The same message with anyone else on it, even in Bcc: not private. Addresses are compared in lower case, without display names; for Gmail addresses, dots and `+tags` are ignored.
- **Per message, not per thread.** In a thread with other people, only the private messages are dropped and the rest are kept. A thread left with no messages is dropped whole, with its id, subject and date. A thread's date, sender and subject come from the messages that are kept.
- **Before anything else.** The desk reads each matching thread and screens it before listing, counting toward `--max` or `more_matched`, or splitting the `--chars` budget, so private mail takes no budget and leaves no trace in the numbers. It stops reading once it has one more kept thread than `--max`.
- **Quotes too.** A kept message that quotes a private one ("On ... wrote:", a forwarded or Original Message block, `> ` lines) loses that quote in clean text (`[quoted message removed]`). With `--full`, the quoting message is left out whole.
- **Fails closed.** A message whose headers are missing or cannot be read is withheld, and so is a thread that cannot be read or screened.
- **What the agent learns.** Each lookup says `"withheld_private": N`, a count of messages and nothing else.
- **What you see.** After the search, the desk shows you each withheld message's sender, subject and date, on your screen only.
- **Attachments and sent checks.** `attachments` brings only the files of kept messages; a thread of only private messages is refused with the same words as a thread the agent was never sent. `sent` never counts a private message as proof that a draft went out.
- **Forwards between you are opened up, one message at a time.** A third-party message that one of you forwarded to the other (Gmail's "Forwarded message", Apple's and HEY's "Begin forwarded message:", Outlook's "Original Message" or From/Sent/To block) is released on its own when its own From, To, Cc and Date read cleanly and name someone outside the set. The agent gets that message's headers, date, subject and text as its own item (`"id": "fwd-THREAD-N"`, `"released_from_private_forward": true`), and `"released_forwards": N` per lookup; never the forwarder's note, the wrapper's headers or date, or another block. It is matched by its own sender, recipients, words and date: `--from lawfirm.example` finds the firm's message, `--from` your partner does not return it. The wrapper still counts in `withheld_private`. A block with unreadable headers, a block only among you, and a quote of private mail inside a block stay withheld (with `--full`, a block holding such a quote is withheld whole). The desk lists each one for you ("1 forwarded third-party message would be released") and asks `y`, `f` (send the rest, keep the forwards) or `N`. Its attachments and replies to it are not available. Set `release_private_forwards = false` to keep every forward withheld, as in 0.8.0.
- **Only you set it.** No agent flag or JSON field touches it, and unknown fields are refused. No address is built into the code. With no private set at all, the desk refuses agent requests and `fingeronit doctor` fails, until you add one (in `lockenv.local.cfg`, so it stays out of git). `doctor` lists the active sets.
- **Your own commands are not filtered.** `find`, `export`, `nl`, `session` and `run` are yours; `export --respect-private` opts in.

**What an agent may ask for.** A request is wrapped so it cannot grow:

- **Every lookup is narrow.**
  - One full address: `--from` (mail they sent) or `--to` (mail sent to them). `--from` may name one domain instead (`--from example.com`: mail from any address there); the desk shows it as a whole domain. Wildcards, and a domain with `--to`, are refused.
  - Topic words (`--about`) are optional. Without them a lookup is all mail from (or to) that address or domain in the window, up to the thread cap; the desk says "any topic".
  - One to six words about the topic. Filler such as "all", "email" or "subject", and search operators, are refused.
  - A time window: `--days`, 90 at most.
  - A cap: `--max` threads, 5 at most, default 3.
- **A request holds up to 3 lookups**, chained with `--then`. One fingerprint covers them all, for one stated purpose.
- **Broad purposes are refused**, such as "all emails", "every subject", "export", "dump" or "ever".
- **Results are checked, not trusted.** fingeronit keeps only threads that really are from the named address (or an address at the named domain) and inside the window. Search snippets are dropped.
- **The agent controls how much text, within your cap.**
  - `--chars N` sets the text budget for the whole request: 20,000 by default, up to `agent_max_chars` (60,000).
  - A long thread keeps its newest end, so the latest message survives the cut. `--oldest` keeps the start instead.
  - A thread found by two lookups is sent once.
  - Each text says how much was left out.
  - Each message is headed with From, To, Cc and Bcc (Bcc only for mail you sent).
  - Text is clean by default: quoted history that repeats the thread is dropped, and HTML is stripped the way bleach would, so the budget goes to new text. An agent can ask for `--full` instead; the desk shows you which.
- **One approval answers one request.** Nothing is cached. The next request needs your finger again.
- **The limits live in `lockenv.cfg`** (`agent_max_days`, `agent_max_threads`, `agent_max_lookups`, `agent_max_chars`). Settings there can only lower the ceilings built into `lib/job.py`.

`fingeronit ask --check ...` shows what you would read, without asking you. `fingeronit ask --help` lists the rules for the agent.

**Leave a draft (HEY only).** An agent can write an email for you to send:

```sh
bin/fingeronit draft --purpose "Send Pat the deck we discussed on Monday" \
  --to pat@acme.example --subject "The deck" --body-file /path/body.md \
  --attach ~/work/deliverables/deck.pdf
```

- **It never sends.** There is no send flag, in the flags or the JSON form, and the desk only ever runs HEY with `--draft`. You send it from HEY yourself.
- **You see all of it first:** the purpose, To, Cc, Subject, the whole body, and each attachment's name, path, size and hash. Then `y` (Touch ID), `e` (edit the body in `$EDITOR`), or no.
- **The bytes you see are the bytes attached.** The desk copies each file into a private folder when it shows it, and attaches those copies.
- **New folders are asked about at the desk, not set up in advance.** A file from a folder listed in `agent_draft_folders` (`lockenv.cfg`) attaches as usual. A file anywhere else in your home folder is shown under "Not in a folder you have allowed", and you answer `y` (this draft only) or `a` (save it, and allow that folder from now on; the desk adds it to `lockenv.cfg` after Touch ID). Files outside your home folder, symlinks, hidden files, `~/.config`, `~/.ssh`, keychains and this folder are always refused.
- **Replies only to threads you already sent the agent.** `--reply-to-thread ID` works only for a thread an approved `ask` returned in the last 30 days.
- **Limits** (`lockenv.cfg`): 10 recipients, 20,000 characters of body, 10 files, 12 drafts an hour.
- **Size follows the mail service, not fingeronit.** HEY publishes no attachment limit and sends big files as download links ([HEY](https://www.hey.com/features/big-files/)), so HEY drafts have no size cap. Gmail allows 25 MB per message ([Google](https://support.google.com/mail/answer/6584)). Add `agent_draft_max_mb = N` to `lockenv.cfg` for a lower cap of your own. Over a limit, the refusal names the file that tipped it, so the agent can offer a link.
- **The agent gets back** the draft id and each attachment's name, size and hash. No mail content.
- **It is told whether you edited the body.** `"body_edited": true|false` says if you changed the body (`e`) before saving, and `"body_requested_sha256"` is the hash of the body the agent proposed, so it can record which text that was. If you edited it, the agent learns only that: not what you wrote, and not a hash of it (a hash of text you typed would let an agent test guesses at it). Putting the text back as it was counts as not edited.

**Learn whether a draft was sent (HEY only).** An agent that left a draft can ask whether it was later sent, without reading any mail:

```sh
bin/fingeronit sent --draft-id 777
```

- **It goes through the same desk.** You see the draft (id, recipients, subject, when saved), approve with Touch ID, then see the answer before the agent does. The door opens once, lists your drafts, and (only if the draft has left them) reads the one thread the draft belongs to.
- **Only drafts fingeronit saved.** The desk remembers each draft id it saved for 30 days (`desk-issued`, next to the seal's other records, like the thread ids an `ask` returned). Any other id is refused. The agent names nothing but the id: the recipients, subject and thread come from that record, so a request cannot point the lookup anywhere else. Limit: 20 checks an hour (`agent_sent_checks_per_hour`, 60 at most).
- **The answer:** `{"ok": true, "draft_id": "777", "state": "sent" | "still_draft" | "unknown", "sent_at": "2026-11-21T14:03:00Z" | null, "note": "..."}`. Nothing else.
- **How far HEY is trusted.** A draft still in HEY's drafts is `still_draft`. A draft that has left them might have been sent, discarded, or turned into another draft, and HEY does not say which, so "gone" alone is never "sent". It is `sent` only when the draft is gone and a message in the draft's thread (a reply's thread, or the thread with the draft's subject sent to its address) was created after the draft was saved and is addressed to every address the draft had: `sent_at` is that message's time. Anything else is `unknown`. There is no `deleted`: HEY has no signal that tells a discarded draft from one sent somewhere fingeronit cannot see. The known gap: a draft you discard, followed by a different message you send to the same person in the same thread, reads as `sent`.

**Exit codes, for `ask`, `draft` and `sent`:**

| Code | Meaning |
| --- | --- |
| 0 | Sent, or draft saved. |
| 2 | Refused: the reason is in the JSON. |
| 3 | You said no, or kept the results. |
| 4 | The mail service failed. |
| 5 | Touch ID was cancelled. |
| 75 | No desk is open, or it closed mid-request. The agent hears within seconds. |
| 124 | Timed out. |

**Attachments for agents.** An agent asks for the files of one thread:

```sh
bin/fingeronit attachments --purpose "Read the signed lease Christine attached" --thread 123456
```

- **Only a thread the agent was already shown.** The thread id must come from an ask you approved and sent in the last 30 days. Any other id is refused before you are asked.
- **You decide, twice.** The desk shows the purpose and the thread; `y` raises Touch ID. The door opens, the desk saves that thread's attachments into a private folder, and the door shuts. Then you see each file's name, size and hash and choose whether they go to the agent.
- **Never a private message's files.** The thread is screened first: attachments of private messages are left out (you are told how many), and a thread of only private messages is refused as if it had never been sent.
- **Where they land.** On yes, the files are copied to `~/fingeronit-attachments/THREAD-ID/` (mode 700) and the agent gets their paths, sizes and hashes. On no, the review copy is shredded. The same bytes attached twice come once; at most 50 files. Delete that folder whenever you like.

**MCP.** Agents that speak MCP (Claude Code, Claude Desktop and others) can use `bin/fingeronit-mcp` instead of the shell commands. It offers four tools, `ask`, `draft`, `attachments` and `sent`, and each runs `bin/fingeronit COMMAND --json`, so the rules, the desk, Touch ID and the private filter are exactly the same. It runs nothing else and holds nothing. Standard library Python only. To add it to Claude Code:

```
claude mcp add fingeronit -- /full/path/to/fingeronit/bin/fingeronit-mcp
```

A call waits for you at the desk, up to 600 seconds by default (`wait_seconds`, 3600 at most); it sends progress every 15 seconds to a client that asks for it. If your client gives up on long tool calls sooner, raise its tool timeout (Claude Code: `MCP_TOOL_TIMEOUT`, in milliseconds).

**Nudges.** A desk left open in another window is easy to miss, so it nudges you while a request waits: a macOS notification (`terminal-notifier` if installed, else `osascript`) and the terminal bell. It nudges when the request arrives, again every few minutes, and once more shortly before the agent's own `--wait` runs out ("draft 3f2a9c times out in 60 s").

- **A nudge carries no mail.** It says only the kind (`ask`, `draft`, `sent` or `attach`) and a short id, the same six characters the agent prints. The purpose, addresses, subjects and bodies stay in the desk window, because a notification can show on a locked screen or in a screen share.
- **Your settings, not the agent's.** `desk_nudge` (`both`, `notify`, `bell` or `off`), `desk_nudge_minutes` (3; 0 means no repeats) and `desk_nudge_final_seconds` (60; 0 means no last call) in `lockenv.cfg` or `lockenv.local.cfg`. A desk that is open picks up an edit within seconds. No request can set them. The only thing a request supplies is its own `--wait`, which times the last nudge.
- **The agent hears whether you saw it.** When a request times out (exit 124) its JSON says `"desk_saw_it": true` (the desk showed it to you and nobody answered) or `false` (the desk never showed it: busy with another request, or not being watched). That is all the desk can know; it cannot tell "away" from "ignored".

**Failures.** A search or thread read that fails is retried twice by itself, and each retry line shows you why it failed (the mail service's or keeper's last line; it never goes to the agent). If Touch ID is cancelled or the door will not open, the desk asks whether to try the same request again. A draft is never retried on its own, so you never get two copies.

**Know the limit.** fingeronit can stop an agent that only uses `fingeronit ask`. It cannot stop an agent that rewrites fingeronit's own files, or your shell, before you run the desk, because that agent runs as you. Two defenses:

- Run agents in a sandbox that cannot write this folder, such as Claude Code's sandbox, or with this repo outside their writable paths.
- Cancel any Touch ID prompt that appears when you did not just press `y`, or whose code does not match the one on screen.

## Menu bar app

A small macOS app replaces the Terminal window that holds the desk. It lives in the menu bar, can start at login, and pops up a panel for each agent request.

```sh
bin/build-app          # builds app/build/Fingeronit.app (ad-hoc signed)
open app/build/Fingeronit.app
```

- **It runs the same desk.** The app starts `/bin/bash ROOT/bin/fingeronit desk --app NAME` inside a pseudo-terminal and answers by typing the keys you would (`y`, `n`, `a`, `l`, hours). Nothing of the desk is rewritten, and the app never touches the keychain, `var/` or the seal. `bin/build-app` compiles only the app; it never rebuilds or re-signs `bin/finger-touch`.
- **A panel per request** comes to the front with a sound: what is asked, the 4-letter Touch ID code (the same code the Touch ID prompt shows; approve only a prompt that matches), then, after Touch ID, what would go to the agent. Stepped mode: Approve / Deny, then Send / Keep. Drafts: Save / Save and always allow these folders / Deny (editing the body is not offered in the app; use the Terminal desk). Above Approve you can choose "Turn on lazy-trusted for N h": Touch ID asks to turn it on, then for the request. In lazy-trusted mode the panel only informs.
- **Menu:** status line (idle, request waiting, lazy-trusted with time left, desk not running), turn lazy-trusted on or off, Settings, Restart desk, Quit. A desk that exits unexpectedly is restarted with a growing wait (1 to 30 s).
- **Settings:** instance name, default lazy hours, start at login (writes `~/Library/LaunchAgents/com.fingeronit.app.plist`; it takes effect at your next login), the `private_participants` line of `lockenv.local.cfg` (mode 600, other lines kept), Check setup (`bin/fingeronit doctor`), Set up Gmail (opens Terminal on `./fingeronit.sh onboard`, since sign-in needs a terminal), version.
- **Security model.** Only a click on a panel button answers the desk. The app has no socket, URL scheme, AppleScript dictionary, XPC service or other way in, and opens no network listener, so an agent cannot approve through it. (A program that is allowed to control your screen, under System Settings > Privacy > Accessibility, could click any button on any app; that is true of every Mac app and is why Touch ID is still needed.) Lazy-trusted mode is turned on only from the menu or the panel, and always through the desk's own Touch ID gate. Every request still ends in Touch ID, which shows the desk's own prompt text because the desk runs under `bin/fingeronit`.
- **Tests:** `bin/build-app --test` runs the app's self-test (event parser, panel state machine, the login item written to a temporary home, private participants, a pty check) and drives a stub desk through the app's own pty code. The `desk --app` event protocol is tested in `bin/ux-test` (`UX_ONLY=app bin/ux-test` runs just that part).

### The `desk --app` event protocol

With `--app` the desk prints the usual text and, for each step, one more line: the ASCII record separator (0x1e), a JSON object, a newline. Prompts still read from the terminal.

| event | fields | when |
| --- | --- | --- |
| `ready` | name, provider, version | the desk is open |
| `waiting` | lazy_until (epoch, 0 = off) | the desk is idle again |
| `request` | kind (ask, draft, sent, attach), id (6 chars), text, lazy | a request is shown |
| `prompt` | q (approve, send, draft, retry, lazy_hours), keys | the desk is about to read an answer. approve: `y`, `n`, `l1-24` (`lN` = lazy-trusted for N hours, then approve); send: `y`, `n`, and `f` when forwards were released; draft: `y`, `n`, and `a` when folders are outside the allowed ones; retry: `y`, `n`; lazy_hours: `1-24` |
| `touch_code` | code, for (request, lazy) | the code on the next Touch ID prompt |
| `review` | kind, id, text, note | what would go to the agent |
| `result` | id, outcome (sent, said_no, kept, failed), message | the agent was answered |
| `lazy` | on, until, why (desk, start, panel, ended, expired, refused) | lazy-trusted changed |
| `closed` | | the desk closed |

## What it protects, and what it does not

| Protected | Not protected |
| --- | --- |
| Your HEY or Gmail login on disk: encrypted, with the key behind Touch ID. | The first sign-in, which happens on your side before it is sealed. |
| The open login, from other programs running as you (with the keeper). | A program running as you can type into your terminal while a session is open. Keep untrusted programs out of that terminal. |
| `hey` or `gmail` being run without you: every unlock needs your fingerprint, and names the command. | A Touch ID prompt you approve without reading. Cancel any you did not just ask for. |
| Injected code skipping Touch ID: `bin/build` signs with the hardened runtime. | Exports, while they exist. Deleted files can survive in Spotlight, Time Machine snapshots, or APFS free space. |
| Token printing and settings changes through `fingeronit run`. | The audit log under `var/instances`, which records times, senders and commands in plain text. |
| An agent asking for more than one narrow lookup: `fingeronit ask` refuses it before you are asked, and the desk checks it again. | What you send an agent. Once sent, it is as private as the agent and its logs. |
| Mail only among your private participants (`private_participants` in `lockenv.cfg`), from agents: the desk drops each such message before anything is listed, counted or sent. | Private words in a message that also has someone else on it, unless they are a quote of a private message. A private set names only the addresses you list. |
| An agent sending mail: `fingeronit draft` only saves drafts, and you read each one before it is saved. | A draft you send without reading it again in HEY. |
| A Touch ID prompt raised by another program: every prompt fingeronit raises shows a four-letter code that is also in your terminal. | An agent that can rewrite fingeronit's files or your shell before you run it. Keep this folder out of its write access. |

This is one padlock, not a regulated control.

### How the lock works

1. A command or session that needs mail asks `finger-touch` for the key. `finger-touch` asks for Touch ID (or your Mac password if biometrics are unavailable). The keychain item trusts that signed binary only, so `security` cannot read it quietly.
2. `finger-touch` decrypts the sealed login and streams it, with the key, straight into the keeper. Nothing secret is written to a file on your side.
3. The keeper unpacks the login (only the active provider's config dir is allowed in the archive) where only it can read it, and hands back a ticket. `hey` or `gmail.py` runs through the keeper with that ticket, from that terminal.
4. When the command, session or idle timer ends, the keeper reseals the login with the same key and shreds the open copy. A login is only sealed back if it was opened with this box's own key.
5. A watchdog reseals if fingeronit is killed. Ctrl-C and a hangup are ignored while the door reseals, so a second Ctrl-C cannot cut it short. If a crash still leaves scratch behind, fingeronit shreds it on the next start, once no door is open.

### An older HEY CLI login

If the HEY CLI was set up on this Mac before fingeronit, its login may still be in `~/.config/hey-cli` or in your keychain under `hey`, where any copy of `hey` can use it without a fingerprint. The menu flags it, and `fingeronit clean-old` removes it. Then, on hey.com, disconnect any sign-in you do not recognize, and keep the one fingeronit uses.

## For AI agents

If you are an AI agent working in a checkout of this repo, read [`AGENTS.md`](AGENTS.md) first. In short:

- **To get mail,** run `bin/fingeronit ask` (see [Let an agent use it](#let-an-agent-use-it)). Your human approves each request at their desk. Do not ask for more than the task needs.
- **To leave an email for your human to send,** run `bin/fingeronit draft`. It never sends.
- **To read a thread's attachments,** run `bin/fingeronit attachments --thread ID` with a thread an approved `ask` sent you.
- **Private mail is not yours to see.** Messages only among your human's private participants never reach you; each lookup says how many in `withheld_private`. No flag turns this off. A third-party message one of them forwarded to the other may come alone, marked `released_from_private_forward`.
- **You may also run** `bin/build`, `bin/fingeronit doctor`, `status`, `version`, `help`, and `ask`/`draft`/`attachments`/`sent` with `--help` or `--check`. (`sent` asks whether a draft you left was sent; see above.)
- **Do not** run any other `fingeronit` command, or `hey`, `gmail`, `finger-touch`, `finger-seal`, `lib/providers/gmail.py`, or anything in `libexec/`.
- **Do not** read `var/`, audit logs, sealed files, `~/fingeronit-export`, `~/.config/hey-cli`, or `~/.config/fingeronit-gmail`.
- **Do not** search or list the user's email any other way, and do not try to widen a request that was refused or said no to.
- **Do not** edit fingeronit's files in a checkout your human uses for real mail. Develop in a separate clone.
- **You may** read and edit the source (including `lib/providers/`), and run `bin/ux-test`, which drives the whole menu against stub binaries and a stub Gmail provider, a fake home folder and a fake keychain under `/tmp`. It never touches a real seal or real mail.

| Path | What it is |
| --- | --- |
| `fingeronit.sh` | The one script to start from: sets up what is missing, then the menu, the desk, or plain language. |
| `bin/fingeronit` | The CLI and menu (bash), and the provider table. |
| `lib/keeper` | Holds an open login; runs `hey` or `gmail.py` only for its ticket (bash). Mirrors the provider table. |
| `lib/providers/gmail.py` | The Gmail provider: a CLI with the same JSON shapes as `hey`'s, on `/usr/bin/python3`. |
| `lib/job.py` | The shape of an agent request: checks it, describes it, turns it into searches, filters and trims the results. |
| `lib/onboard.py` | `./fingeronit.sh onboard`: the one-time setup page for Gmail. Tested by `tests/test_onboard.py`. |
| `bin/fingeronit-mcp`, `lib/mcp.py` | The MCP server: the four agent commands as MCP tools, through the desk. Tested by `tests/test_mcp.py`. |
| `lib/private.py` | The private-participant filter: which messages are private, quotes of them, and what is left of each thread, its attachments and sent checks. Tested by `tests/test_private.py`. |
| `lib/draft.py` | An agent's draft and sent check: the rules, what you see, and what the agent gets back. Tested by `tests/test_draft.py`. |
| `lib/attach.py` | An agent's attachments request: the rules, and the files' names, sizes and hashes. |
| `lib/FingerTouch.swift` | Touch ID, the keychain key, seal and unseal. Builds `bin/finger-touch`. |
| `lib/FingerSeal.swift` | Seals what the keeper holds. Builds `bin/finger-seal`. |
| `bin/install-keeper` | Creates `_fingeronit`, installs the keeper (and `hey`, `gmail.py`), adds the sudoers rule. |
| `bin/build` | Compiles and signs the Swift tools; fetches and verifies the pinned HEY CLI. |
| `bin/activate` | Puts fingeronit on `PATH`; makes a bare `hey` refuse. |
| `app/`, `bin/build-app` | The menu bar app (Swift) and its build script; see "Menu bar app". |
| `bin/ux-test` | End-to-end test of the menu and exports on stubs, for both providers. |
| `lib/providers/gmail.py` | The read-only Gmail client (Python, standard library only). |
| `tests/test_gmail.py` | Its unit tests, against a fake Gmail. |
| `tests/test_job.py` | Unit tests for the agent request rules. |
| `lib/thread.py` | Turns a thread's JSON into text: From/To/Cc/Bcc headers, and clean mode (the default; `--full` turns it off). Tested by `tests/test_thread.py`. |
| `docs/gmail.md` | How to make your own Google OAuth client. |
| `CHANGELOG.md` | What changed in each version. |
| `lib/nudge.py` | The desk's nudges: a notification and the bell while a request waits, and the mark that tells a timed-out agent whether the desk showed it. Tested by `tests/test_nudge.py`. |
| `lib/local.py`, `docs/local.md` | `fingeronit nl`: the local model's two small jobs, and the guide. Tested by `tests/test_local.py` against a fake Ollama. |
| `lockenv.local.cfg` | Your own settings: the desk's "always allow" folders and `fingeronit nl` changes. Read after `lockenv.cfg`. Not in git. |
| `lockenv.cfg` | The pinned HEY release and checksums, `idle_minutes`, and the agent limits. |
| `docs/fingeronit.svg` | The diagram above. |
| `libexec/hey`, `bin/finger-touch`, `bin/finger-seal` | Built by `bin/build`. Not in git. |
| `var/` | Seals, audit logs, and the open door when no keeper is installed. Not in git. Never read it. |

## Building and testing

- `bin/build` compiles `lib/FingerTouch.swift` and `lib/FingerSeal.swift` with `swiftc -O`, signs them ad hoc with the hardened runtime, downloads the HEY CLI release pinned in `lockenv.cfg`, and checks both the archive (`asset_sha256`) and the `hey` binary (`binary_sha256`). Any mismatch stops it. `--no-hey` skips the download.
- **Do not rebuild `bin/finger-touch` after you have used fingeronit.** The keychain trusts that exact signed binary, so a rebuilt one cannot reach the old key, and your seal is lost. `bin/build` refuses unless you pass `--force`.
- **Intel Macs:** `lockenv.cfg` pins the Apple silicon release. Set `hey_asset` to the `darwin_amd64` file from the [hey-cli releases](https://github.com/basecamp/hey-cli/releases) and update both checksums.
- `bin/ux-test` must end with `ux-test ok`. It also runs the Gmail provider's unit tests (`python3 -I -m unittest discover -s tests`), which fake Google's servers and never go online.
- `idle_minutes` in `lockenv.cfg` sets the auto-close (0 turns it off).

## Remove it

```sh
fingeronit destroy                     # type DESTROY, then a fingerprint: one instance
fingeronit destroy --all               # every instance, the key, and the hey binary
sudo bin/install-keeper --remove   # the _fingeronit user, its folder, the sudoers rule
```

Then delete the folder. Destroying the local seal does not revoke the provider's grant (neither does `hey auth logout`), so if HEY or Google still lists the sign-in, disconnect it on hey.com or in your Google account.

## License

MIT. See [LICENSE](LICENSE).
