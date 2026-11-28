# apple-mail

An agent skill for Apple Mail on macOS ([Claude Code](https://claude.com/claude-code) and other
agents that read `SKILL.md`). It works on the local mail store, so it needs no mail password and
no API.

| Part | Tool | Touches mail? |
|---|---|---|
| Search, read, attachments | `apple-mail.sh` | never: reads Mail's SQLite index and `.emlx` files |
| Drafts | `mail-draft.sh` | adds a draft, never sends |
| Bulk inbox cleanup | `examples/cleanup/*.py` | moves mail of one iCloud account between INBOX and a holding folder |

The search / read tool is from [mitsuhiko/agent-stuff](https://github.com/mitsuhiko/agent-stuff)
(Apache-2.0), with small hardening changes listed in `NOTICE`. Drafts and the cleanup are new.

## Read this before the cleanup part

- **How far it is tested.** The cleanup comes from one real job: one iCloud account, one Mac, an
  inbox of 52,034 messages. The scripts here are a cleaned-up rewrite of the scripts that did that
  job (shared config, no hardcoded ids, extra guards). This published form ran on real
  mail once: the playbook's steps 1 to 9d and the undo, on 150 messages of one iCloud folder
  (2026-11-28). Every message came back, 66 identical copies by a one-off script because the undo
  skipped them; that skip was fixed after the run. No guard refused on that run; their refusals
  have run only against the test stubs. Never run on real mail in this form: `unsub.py`, `unsub_run.py
  --execute`, `make_rule.py` (the AppleScript inside it did run on the real job), the restore of
  identical copies (fixed after the run), and `restore_keeps.py --execute` on more than 1 message
  (the playbook lists it all, under "How far the scripts are tested"). The guards are covered by
  synthetic tests (see "Tests"), which cannot show how Mail itself behaves.
- **iCloud only for anything that changes mail.** `move.py`, `restore_keeps.py` and
  `make_rule.py` refuse `--execute` unless Mail says the account type is iCloud, the only provider
  ever tested. On other accounts search, read, drafts, every dry-run and `checks.py` still work.
- **Nothing here erases mail.** No script deletes, erases or files mail into Trash, and every
  folder name that comes in (holding folder, rehearsal source, rule folder) is refused if it is a
  Trash folder or a system folder (Junk / Spam, Sent, Drafts, Archive). The holding folder must be
  new to the job: an existing folder that already holds mail is refused, and a work dir serves one
  account only. Junk is moved to a holding folder you can look through, and moved back with one
  command. The scripts that drove the permanent erase on the real job are not published: they
  passed review on stub data only, and erased mail kept coming back from the server for days.
  What is known about erasing by hand is in `references/bulk-cleanup.md`.
- **Mail text goes to a language model.** Judging sends, for every inbox message not excluded
  (see below), its sender address and name, date, subject, the first ~220 characters of the body
  and the attachment names to the agent's model. If the owner asks for an erase, the audit sends
  the same for every message in the holding folder. Do not run it on a mailbox whose owner has not
  agreed to that.
- **Moves are real.** `move.py --execute` moves messages on the mail server. Every script that
  changes mail, creates a rule or sends a request is dry-run until `--execute`.
- **Mail must be running** for `move.py`, `restore_keeps.py` and `checks.py holding`, also for
  their dry-runs, and for `make_rule.py --execute`. The first AppleScript call shows the macOS
  Automation prompt. `build.py`, `shards.py`, `to_manifest.py`, `checks.py ids` and `unsub.py` read
  Mail's files only (in a rehearsal, `shards.py` also asks Mail for the account's Trash and Junk).
- **Unsubscribe requests reach the senders.** `unsub_run.py --execute` calls each sender's link.
  It opens only https links to public internet addresses, redirects included: never this Mac or its local network.
- **A Mail rule acts on every account.** The rule `make_rule.py` creates has no account condition,
  so Mail would apply it to every account's new mail. `make_rule.py --execute` therefore refuses
  while Mail has any account besides the one named; an account added later gets the rule too.
- The work directory holds a copy of your mail text. Keep it private and out of git.
- No warranty (see `LICENSE`). Have a backup of mail you cannot lose.

## How the cleanup decides

Each message is judged on its own, not by sender: a first model marks junk, a second, stronger
model rescues anything doubtful. On the real job, sender rules and keywords alone put 3.5% real
mail in the junk pile; the per-message audit found it and it was moved back.

Excluded before judging, by `shards.py judge`:

- every address or `@domain` in `never-touch.txt`. Only what is written there: the agent asks the
  owner who is untouchable. Family and contacts are **not** found automatically unless one of the
  next rules catches them.
- senders on personal-mail domains (gmail.com, icloud.com, outlook, yahoo, ...; full domain match)
- any address the owner wrote to and any thread the owner wrote in (from the Sent folders)
- replied, forwarded and flagged messages

It prints how many messages each rule held back. Only if the owner then asks for an erase is the
holding folder judged a second time (playbook steps 9a to 9d): every message not judged junk goes
back to INBOX, and `checks.py holding` must pass before anyone erases anything by hand.

## Install

```bash
git clone https://github.com/CryptoLisboa/apple-mail-skill.git ~/.agents/skills/apple-mail
```

For Claude Code, link it into its skills folder:

```bash
ln -s ~/.agents/skills/apple-mail ~/.claude/skills/apple-mail
```

The docs assume the path `~/.agents/skills/apple-mail`. Then ask things like "find the invoice
mail from March", "draft a reply to Ana", "clean my inbox". Needs macOS with Mail, `python3`
(standard library only) and `sqlite3`.

## Use the search tool alone

```bash
TOOL=~/.agents/skills/apple-mail/apple-mail.sh
$TOOL search --from "peter@" --subject "dinner" --limit 5
$TOOL info 783660
$TOOL attachment 783660 "Invoice.pdf"
```

The terminal needs Full Disk Access to read `~/Library/Mail`. Drafts and moves use AppleScript and
show the macOS Automation prompt on first use.

## Tests

```bash
python3 -I tests/run.py
```

Synthetic data only: a fake Mail index under a temporary home folder and a fake `osascript` that
answers the scripts' AppleScript. No Mail, no Full Disk Access, no network. They cover the move
checks and stops, the undo and `restore_keeps.py` (back into the recorded source folder only),
`checks.py holding`, every Trash and system-folder guard, the iCloud guard, `make_rule.py`'s
account check, the work-dir, one-account and holding-folder guards, the verdict reader,
`to_manifest.py`, `unsub.py`'s keep filter, that dry-runs change nothing, and that
`judge_prompts.py` writes the same prompts as `judge-workflow.js` (that one needs `node`, and is
skipped without it).

## Layout

- `SKILL.md`: what the agent reads first.
- `references/bulk-cleanup.md`: the cleanup playbook; every claim marked as seen or as a rule.
- `examples/cleanup/`: 13 Python scripts, `judge-workflow.js`, `schema.sql`.
- `tests/`: the synthetic tests.

## License

Apache-2.0. See `LICENSE` and `NOTICE`.
