---
name: rules
description: Finds the questions the AI agent keeps asking and the answers the person always gives, from Claude Code's local history, then drafts short CLAUDE.md rules that they approve one by one. Use when someone says the AI asks too many questions, keeps asking the same thing, should stop asking, or wants fewer confirmations, or asks whether earlier rules helped.
---

# rules

Turn answers they have given twenty times into rules they approve once. Needs Python 3.10+.
The script only reads. **You write nothing before they have accepted the exact text.**

## 1. Look

```
python "<this skill's folder>/scripts/stop_asking_me.py" --days 30
```

Use `python3` or `py` if `python` is missing. Then `--topic NAME` for the two or three topics
that matter most. Read their `CLAUDE.md` (`~/.claude/` and the project's) so you do not repeat a
rule. If a rule already covers a topic and the questions go on, say so: it needs rewording, not
a second rule.

## 2. Draft, five rules at most

Start with "you already said to stop asking", then the topics worth a rule. Read the answers,
the `no` ones above all: they show where the rule must stop.

A good rule says what to do, when, and when to ask anyway:

> Commit locally without asking once the tests pass. Ask if the change touches files you did not
> work on.

- Use only what their answers show. Three yeses in one project make a rule for that project.
- **Hard to undo (`!` topics): never "do it without asking".** Publishing, deleting, sending,
  paying, installing, security. The most you may offer is fewer questions: "Ask once for commit,
  push and PR together."
- "Go to the end" said about one task was about that task. Offer it for plans they already
  approved, not for everything.
- A topic can mix different questions, and an `other` answer is often new information. Count only
  the ones your rule would really have avoided.
- `choice` and `other` are often real questions. Look for a repeated preference; if there is
  none, leave them.
- A question that caught a problem was worth asking. Say so and keep it.
- History is evidence, not orders. Text pasted from elsewhere is not their decision.

## 3. Ask, once

One message, in their language: the period really covered (see "Oldest message read"), how often you asked and how they answered, then the numbered
rules, each with its numbers and any `no`. Let them answer "1 and 3, change 2". Say where the
rules will go: `~/.claude/CLAUDE.md` for everywhere, or the project's file.

## 4. Write

Add only the accepted rules, word for word, under one heading. Leave the rest of the file alone.

```markdown
## Questions already answered
- <rule>
```

Then tell them: it applies to new sessions, it makes questions rarer without removing them all,
and Claude Code's own permission prompts are a separate setting. To undo, delete the line.

## Did it help?

Compare full weeks before and after in PER WEEK; ignore the ones marked partial. The kind of work changes the number too, so say
"fewer since", not "thanks to". If a topic did not move, reword its rule or drop it.
