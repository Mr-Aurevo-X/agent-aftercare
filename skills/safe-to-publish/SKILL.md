---
name: safe-to-publish
description: Checks a Git repository for private things before it goes public - keys and passwords, your own e-mail, real name, user folder paths, risky files - in the files, the whole commit history, commit messages and author addresses. Use before making a repo public, open-sourcing a project or pushing to a public repo, or when someone asks whether a repo leaks personal data. Read-only.
---

# safe-to-publish

Look before it goes public. Needs Python 3.10+ and Git. The script only reads, offline.

## 1. Check

```
python "<this skill's folder>/scripts/safe_to_publish.py" "<repo>" --word "Real Name"
```

Use `python3` or `py` if `python` is missing. Add `--word` for each thing only they know is
private: real name, client, employer, unreleased project. Ask for those once if you do not know
them. They stay on this computer. Exit code 1 means something was
found, 2 that the check did not finish: then you know nothing.

## 2. Read what it cannot

- Every place listed: is it real, an example, or already public on purpose?
- The files under NOT READ and BINARY, as far as you can: screenshots (names, tabs, addresses), documents,
  databases, archives. Name the ones you could not check.
- README, notes and comments, for private projects or people mentioned in plain words.

## 3. Answer

In their language: **do not publish yet**, **fine after these fixes**, or **nothing found**.
Never say "safe" or "guaranteed". List what blocks first, with file and commit. Do not repeat a
secret, even partly masked ones you saw while reading.

**Already public?** Say so: treat every key found as seen by others, and explain that removing
something now does not take it back from copies.

## 4. Fix, only when asked

- **A key or password that was ever pushed or shared: replace it at the provider first.** Cleaning
  the repo does not make it secret again.
- **Only in the files:** remove it, use a setting or an ignored file.
- **In the history or author address:** deleting the file is not enough. The simplest fix for a
  repo not yet public is a new repo with one clean commit. Rewriting history changes every commit
  and breaks other copies: explain it, back up, get a yes.
- **Author e-mail:** GitHub gives a `noreply` address under Settings > Emails. It only applies to
  new commits.
- Run the check again after fixing. Publishing itself needs their explicit yes.

For a deep key search, add [gitleaks](https://github.com/gitleaks/gitleaks): it knows far more key
shapes. This check adds the personal side.
