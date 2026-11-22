# Plain language, with a local model

`fingeronit nl` lets you ask in your own words:

```sh
fingeronit nl "find all the emails from Hyatt"
fingeronit nl "what's my Hyatt Global Rewards number"
fingeronit nl "let agents look back 180 days"
fingeronit nl                      # asks what you want
./fingeronit.sh "find all the emails from Hyatt"   # the same, from the one script
```

It is also in the menu: "Ask in plain words".

A model running on this Mac (through [Ollama](https://ollama.com)) turns the
sentence into an ordinary fingeronit command. Then:

1. **You see the plan and the exact command** (`Same as: fingeronit find ...`), and say `y`.
2. **A search asks for Touch ID**, like every other way into your mail. The door shuts straight after.
3. **For a question**, the local model reads the threads it found and answers with a quote from the mail. fingeronit checks the quote is really in the mail, and that the answer is in the quote, before showing it.

It only reads mail and changes fingeronit's own settings. It cannot send, reply,
delete, archive or move anything: those requests are turned down.

## Setup

1. Install Ollama and start it (`open -a Ollama`, or `ollama serve`).
2. Pull the model: `ollama pull gemma4:12b-it-qat`.
3. Check: `./fingeronit.sh setup` (it offers to download the model if it is missing), or `fingeronit doctor`.

Settings, in `lockenv.cfg` (defaults) or `lockenv.local.cfg` (yours):

| Setting | Default | What it is |
| --- | --- | --- |
| `local_model` | `gemma4:12b-it-qat` | The Ollama model. |
| `local_url` | `http://127.0.0.1:11434` | Must be this Mac. Anything else is refused, because mail text is sent to the model. |
| `local_timeout` | `240` | Seconds to wait for one answer from the model. The first answer also loads the model. |
| `local_ctx` | `8192` | The context window asked for. Each prompt stays well under it. |

To change the model in plain language: `fingeronit nl "use granite4.2:8b as the local model"`.

## Which model

Measured on this Mac (M1, 16 GB), on 12 test sentences: finds, questions,
settings, and requests it must turn down.

| Model | Right | Planning | Reading one part | Notes |
| --- | --- | --- | --- | --- |
| `gemma4:12b-it-qat` | 12 of 12 | 35 to 55 s | 60 to 80 s | **The default.** Best at the sender, the words, the time window, and settings. |
| `granite4.2:8b` | 11 of 12 | about 20 s | | Faster. Missed "my landlord about the lease". |
| `granite4.2:3b` | 9 of 12 | about 11 s | | Too often wrong: read a settings change as a status check. Not recommended. |
| `hey-local` | not used | | | The same Gemma weights, with a system prompt telling it to run `hey` itself. That would bypass fingeronit, so fingeronit does not use it. |

**What to expect with the default:**
- A list ("find all the emails from Hyatt") takes about a minute before the Touch ID prompt.
- A question takes 2 to 6 minutes in all, since each part of mail read costs about a minute.
- The first request after a while also loads the model (7 GB), which adds time.
- With more free memory it is several times faster: this Mac had about 15% free while measuring. Quit big apps first, or switch to `granite4.2:8b`.

## What it does with your words

**A list** ("find all the emails from Hyatt"): one lookup of mail whose sender's
name or address contains `hyatt`, up to 25 threads, as far back as you said
(10 years when you say "all").

**A fact** ("what's my Hyatt Global Rewards number"):

- Two lookups under one Touch ID: the sender with a few words from your sentence, and the sender alone, in case the words are wrong. Hyatt's program, for example, is called World of Hyatt now.
- Up to 5 threads each, with clean text (quoted history that repeats the thread is left out).
- The model then reads them in parts of about 4,500 characters, best matches first, 6 parts at most, and stops at the first answer it can quote.

**A setting**: it shows the setting's current value and the new one, and writes
to `lockenv.local.cfg` after your yes. Only these can be changed: `idle_minutes`,
`agent_max_days`, `agent_max_threads`, `agent_max_lookups`, `agent_max_chars`,
`agent_drafts_per_hour`, `agent_draft_max_files`, `agent_draft_max_mb`,
`agent_draft_folders` (adds a folder) and `local_model`. Checksums and the HEY
version can never be changed this way.

**Status, doctor, desk**: runs `fingeronit status` or `doctor`, or tells you how to open the desk.

## Keeping the model's job small

A small model does well when each job is small and its output is checked:

- **The plan prompt is about 800 tokens**: a short rule list and six examples. The model writes a few fields of JSON, held to a schema by Ollama, at temperature 0.
- **Some things never depend on the model.** A sentence that starts with send, reply, forward, delete, archive or move is turned down before any model sees it. A sentence that asks a question always reads the mail and looks for the answer.
- **Python does the rest.** It tidies the sender ("Hyatt Hotels" becomes `hyatt`), drops filler words, picks the lookups, and applies the same rules as `fingeronit find`. A plan that breaks them is sent back to the model once with the reason, then refused with examples.
- **Reading is one part at a time**, never a whole mailbox, so a 4,000-token window is enough.
- **An answer needs evidence.** One the mail does not bear out is thrown away and counted ("1 answer thrown away: the quote was not in the mail").

## When something goes wrong

| What you see | Exit | What to do |
| --- | --- | --- |
| `Ollama is not running at ...` | 3 | `open -a Ollama` (or `ollama serve`), then try again. Nothing was opened. |
| `the model ... is not installed. Run: ollama pull ...` | 3 | Pull it, or set `local_model` to one you have (`ollama list`). |
| `the local model took over 240s` | 3 | It may still be loading the first time: try again. Otherwise raise `local_timeout` or use `granite4.2:8b`. |
| `local_url must point at this Mac` | 3 | Set `local_url` back to `http://127.0.0.1:11434`. |
| `I could not turn that into a fingeronit request` | 4 | Name who sent it or what it is about. The examples are printed. |
| `That is not something fingeronit can do` | 4 | Sending, replying, deleting and moving are not possible. |
| A refusal | 2 | The plan broke a rule (a one-letter sender, too many days). Say it differently. |
| `Nothing found yet: Touch ID was cancelled` | 5 | Run it again when you mean to. |
| `Nothing found yet: the mail service failed` | 4 | HEY or Gmail did not answer, after 3 tries. Check your connection. |
| `Nothing matched.` | 6 | Try a longer window, another spelling, or the sender's exact address. |
| `Not found. The local model read ...` | 6 | The threads are listed. Read them yourself with the `Same as:` command plus `--read`, or ask with other words. |
| `The threads were found, but the local model is not answering` | 3 | Same: read them with the `Same as:` command. |

`fingeronit find` is the same search without a model, if you would rather type the flags:

```sh
fingeronit find --sender hyatt --days 3650                 # list
fingeronit find --sender hyatt --about rewards --read      # with the text
fingeronit find --help
```

## Privacy

- **The model runs on this Mac.** `local_url` must be `127.0.0.1`, `localhost` or `::1`.
- **What it sees:** your sentence, and the clean text of the threads you approved, one part at a time.
- **Nothing is kept by fingeronit.** The answer file is shredded when the command ends. Ollama does not store API prompts unless you turn on its debug logging (`OLLAMA_DEBUG`).
- **The audit log** records each find (`find`, `find-failed`) and setting (`nl-setting`), but no mail.

## For agents

`nl` and `find` are your human's commands, run in their own Terminal with Touch
ID. Agents use `fingeronit ask` through the desk, as before.
