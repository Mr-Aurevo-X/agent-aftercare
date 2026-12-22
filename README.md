# agent-aftercare

**Your AI agent finished. Now what did it do, what did it forget, and can you undo it?**

[Français](README.fr.md)

Six skills for Claude Code, one install. They read the history already on your computer and answer
the questions that come *after* the work.

| Command | Question |
|---|---|
| `/aftercare:receipt` | What did the AI install, change, delete or publish? |
| `/aftercare:loose-ends` | What did we start and never finish? |
| `/aftercare:bring-back` | Can I get the earlier version of this file? |
| `/aftercare:safe-to-publish` | Does this repo show something private? |
| `/aftercare:rules` | Why does it keep asking me the same thing? |
| `/aftercare:blame` | What changed just before my PC broke? *(Windows)* |

You can also just ask: *"where did I leave off?"*, *"get yesterday's version of config.json back"*.

## Install

Needs Python 3.10+. `blame` needs Windows 10/11 instead. In Claude Code:

```text
/plugin marketplace add Mr-Aurevo-X/agent-aftercare
/plugin install aftercare@agent-aftercare
```

Already using agent-did-what, stop-asking-me or pc-blame? They are included here as `receipt`,
`rules` and `blame`: uninstall the separate ones to avoid doubles.

## What it looks like

```text
LOOSE-ENDS  last 14 days, 31 sessions   (read-only, invented example)

THE AGENT ASKED, YOU NEVER ANSWERED (2)
  2026-01-12  4f1c09aa  Shop checkout  [shop]
      Shall I also fix the rounding on refunds?

GIT WORK NOT SAVED OR NOT SENT, RIGHT NOW (1)
  /home/you/shop  3 commits not pushed
```

## Promises

- **The scripts read.** Only `bring-back --save` writes, to a new file, and it refuses to
  overwrite. The agent is told to ask before it changes anything.
- **No network, no dependencies.** Your agent does read the output, under its own privacy terms.
- **Known secret shapes are masked.** Masking can miss one.
- **Signs are not proof**, and each skill says so.

## Limits

- Claude Code's own history only, and it deletes old history: after 30 days by default.
- `loose-ends` and `rules` understand French and English.
- `bring-back` cannot recover what a command, a script or you changed.
- `safe-to-publish` knows common key shapes and personal traces. It does not open pictures or
  documents. For keys alone, [gitleaks](https://github.com/gitleaks/gitleaks) goes deeper.

How it works: [docs/design.md](docs/design.md). Tests: `python -m unittest discover -s tests`. License: MIT.
