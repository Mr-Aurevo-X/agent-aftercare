# Design

One plugin, six skills. Each skill is a `SKILL.md` (what the agent must do and must not claim) and
a script that collects facts. Scripts do not share code, so a skill folder can be copied alone.

| Skill | Reads | Decides |
|---|---|---|
| receipt | commands and edits in the history | known patterns for installs, settings, deletions, pushes |
| rules | questions and the replies to them | repeated topics with at least 80% agreement |
| loose-ends | last words, plans and Git state of each session | nothing: it lists signs, the agent checks them |
| bring-back | `file-history` copies, and the text stored with each edit | same content is one version; exact copies win |
| safe-to-publish | files, all branches, messages, authors | known key shapes, own e-mail, user name, given words |
| blame | Windows event logs and install dates | changes dated just before the trouble |

## Choices

- **History lives in `~/.claude`** (or `CLAUDE_CONFIG_DIR`). Its format is not documented and can
  change: unknown or broken lines are skipped.
- **A version is identified by its content**, with Windows and Unix line endings treated alike.
- **`--save` opens the target in "must not exist" mode**, so even a race cannot overwrite a file.
- **Git runs read-only**, without optional locks, file monitors, external diffs or text filters.
- **Ignored files are not checked by safe-to-publish**: Git would not publish them.
- `receipt`, `rules` and `blame` come from agent-did-what 0.1.1, stop-asking-me 0.1.0 and pc-blame 0.1.0.
