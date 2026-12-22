#!/usr/bin/env python3
"""List what was started with Claude Code and maybe never finished. Read-only."""
import argparse, json, os, re, subprocess, sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

SECRETS = [
    (re.compile(r"(://[^\s/:@]*:)[^\s/@]+@"), r"\1***@"),
    (re.compile(r"\b(sk-|gh[pousr]_|github_pat_|glpat-|xox[abprs]-|npm_|pypi-|hf_|AKIA|ASIA|AIza|eyJ)[\w\-.]{12,}"), "***"),
    (re.compile(r"(?i)((?<![\w-])[\w-]{0,60}?(?:password|passwd|secret|token|api[_-]?key)[\w-]{0,60}[\"']?\s*[=:]\s*[\"']?)[^\s\"'&;,]+"), r"\1***"),
]
LEFT = re.compile(r"(?i)\b(il (te |vous |me )?reste (donc |encore |aussi |surtout |seulement |juste )?([àa]\b|une?\b|deux|trois|quatre|cinq|six|plusieurs|quelques|des\b|les?\b|la\b|\d)|reste à (faire|v[ée]rifier|tester|corriger)|pas encore|je n.ai (pas|rien) (pu\b|encore\b|test|v[ée]rifi)\w*|"
                  r"non (test|v[ée]rifi)[ée]|[àa] faire (de ton|par toi|[àa] la main)|en attente|en suspens|not yet|still (needs?|to do|open|missing)|"
                  r"(have|has|did)(n.t| not) (yet |been )?(test|verif|tried|run|check|touch)\w*|remaining|follow-?ups?|left to do|untested|todo)\b")

NOTHING = re.compile(r"(?i)\bne reste (aucune?|rien|plus (rien|aucune?))|\b(aucune?|rien|nothing|no|none)\b[^,;.]{0,40}(en attente|en suspens|remaining|left to do|follow-?ups?)")

def clean(text, size=200):
    for pattern, replacement in SECRETS: text = pattern.sub(replacement, text)
    text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", re.sub(r"[*`#]+", "", text)).split())
    return text if len(text) <= size else text[:size - 3] + "..."

def sentences(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    for line in text.splitlines():
        for part in re.split(r"(?<=[.!?])\s+", line):
            if part.strip(): yield part.strip()

def question(text):
    parts = list(sentences(text))
    return clean(parts[-1]) if parts and re.sub(r"[*_`\s]+$", "", parts[-1]).endswith("?") else None

def person(row):
    """What the person typed, or None for tool results and app messages."""
    if row.get("isMeta") or row.get("isCompactSummary") or row.get("toolUseResult") is not None: return None
    content = (row.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content): return None
        content = "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(content, str): return None
    content = re.sub(r"<(system-reminder|ide_\w+)>.*?</\1>", "", content, flags=re.S).strip()
    if content.startswith(("<command-name>", "<command-message>")): return "(command)"
    return None if not content or content.startswith(("<", "[SYSTEM NOTIFICATION", "This session is being continued")) else content

def update_plan(plan, name, data):
    items = data.get("items") if name.endswith("update_plan") else data.get("todos") if name == "TodoWrite" else None
    if isinstance(items, list): return [[str(i.get("content", "")), i.get("status")] for i in items if isinstance(i, dict)]
    if name == "TaskCreate": return plan + [[str(data.get("subject", "")), "pending"]]
    if name == "TaskUpdate":
        try: plan[int(data.get("taskId")) - 1][1] = data.get("status") or plan[int(data["taskId"]) - 1][1]
        except (TypeError, ValueError, IndexError): pass
    elif name.endswith("update_plan"):
        done = data.get("done") if isinstance(data.get("done"), list) else []
        if data.get("advance"):
            now = next((n for n, i in enumerate(plan) if i[1] == "in_progress"), None)
            if now is not None: plan[now][1] = "completed"
            following = next((i for i in plan if i[1] == "pending"), None)
            if following: following[1] = "in_progress"
        for n in done + [data.get("start")]:
            if isinstance(n, int) and 0 < n <= len(plan): plan[n - 1][1] = "completed" if n in done else "in_progress"
    return plan

def read_file(path):
    s = dict(id=Path(path).stem, title="", folder="", last="", ask=None, waiting=None, interrupted=False, plan=[], left=[], turns=0, tools=0)
    folders, text, spoke = set(), "", None
    def close():
        parts = list(sentences(text))
        for n, part in enumerate(parts):
            if not LEFT.search(part) or NOTHING.search(part) or part.endswith("?") or re.match(r"(?i)[#*\s]*(pourquoi|why)\b", part): continue
            title = part.rstrip("*_ ").endswith(":") or part.startswith("#")          # a heading says nothing without its list
            s["left"].append([s["last"][:10], clean(" ".join(parts[n:n + 3]) if title else part, 260)])
    try: handle = open(path, encoding="utf-8", errors="replace")
    except OSError: return None
    with handle:
        for line in handle:
            if '"tool_result"' in line and '"text"' not in line[:300] and "[Request interrupted" not in line: continue
            try: row = json.loads(line)
            except ValueError: continue
            if not isinstance(row, dict) or row.get("isSidechain"): continue
            s["title"] = row.get("customTitle") or s["title"] or row.get("aiTitle") or ""
            kind = row.get("type")
            if kind not in ("user", "assistant"): continue
            if isinstance(row.get("cwd"), str): s["folder"] = s["folder"] or row["cwd"]; folders.add(row["cwd"])
            if kind == "assistant":
                blocks = (row.get("message") or {}).get("content")
                for b in blocks if isinstance(blocks, list) else []:
                    if not isinstance(b, dict): continue
                    if b.get("type") == "text" and str(b.get("text", "")).strip(): text, spoke = b["text"], "agent"
                    elif b.get("type") == "tool_use" and isinstance(b.get("input"), dict): s["tools"] += 1; s["plan"] = update_plan(s["plan"], str(b.get("name")), b["input"])
                s["last"] = str(row.get("timestamp") or s["last"]); continue
            said = person(row)
            if said is None: continue
            if said.startswith("[Request interrupted"): s["interrupted"] = True; continue
            close(); text, spoke = "", "person"; s.update(waiting=None if said == "(command)" else clean(said), interrupted=False, turns=s["turns"] + 1, last=str(row.get("timestamp") or s["last"]))
    close()
    if spoke != "person": s["waiting"] = None
    # "What do you want to do?" after a lone "hello" is not a loose end.
    s["ask"] = question(text) if spoke == "agent" and (s["turns"] > 1 or s["tools"]) else None
    plan = s["plan"]; pending = [n for n, i in enumerate(plan) if i[1] == "pending"]
    # The app ticks the last running step itself, so a lone running step is not a loose end.
    s["steps"] = [clean(i[0], 90) for n, i in enumerate(plan) if i[1] == "pending" or (i[1] == "in_progress" and pending)]
    s["plan"] = len(plan); s["folders"] = sorted(folders)
    return s if s["turns"] else None

def git(folder, *args):
    try: r = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", folder, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired): return None
    return r.stdout.strip() if r.returncode == 0 else None

def repo_state(top):
    changed, ahead, stash = git(top, "status", "--porcelain"), git(top, "rev-list", "--count", "@{u}..HEAD"), git(top, "stash", "list")
    remote, when = git(top, "remote"), git(top, "log", "-1", "--format=%cs")
    if changed is None: return dict(path=top, error=True)
    unsent = git(top, "rev-list", "--count", "HEAD", "--not", "--remotes") if ahead is None and remote else ahead
    return dict(path=top, uncommitted=len(changed.splitlines()), files=[clean(l.strip().split(" ", 1)[-1], 60) for l in changed.splitlines()[:3]], unsent=int(unsent or 0),
                tracked=ahead is not None, stashes=len((stash or "").splitlines()), remote=bool(remote), last_commit=when)

def git_line(p, sessions):
    if p.get("error"): return f"  {p['path']}  could not be read"
    count = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"
    parts = [count(p["uncommitted"], "changed file") + f" ({', '.join(p['files'])}{', ...' if p['uncommitted'] > 3 else ''})"] if p["uncommitted"] else []
    if p["unsent"]: parts.append(count(p["unsent"], "commit") + (" not pushed" if p["tracked"] else " that exist only here (branch never pushed)"))
    if p["stashes"]: parts.append(count(p["stashes"], "stash") if p["stashes"] == 1 else f"{p['stashes']} stashes")
    same = lambda f: (f.replace("\\", "/").rstrip("/") + "/").lower().startswith(p["path"].rstrip("/").lower() + "/")
    ids = [s["id"][:8] for s in sessions if any(same(f) for f in s["folders"])][:3]
    return f"  {p['path']}\n      {'; '.join(parts)}. Last commit {p['last_commit'] or 'none'}." + (f" Sessions: {', '.join(ids)}" if ids else "")

def report(base, days, workers=1, with_git=True):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    files = sorted((p for p in (Path(base) / "projects").glob("*/*.jsonl") if p.stat().st_mtime >= since.timestamp()), key=lambda p: -p.stat().st_size)
    if workers > 1 and sum(p.stat().st_size for p in files) > 30_000_000:
        with ProcessPoolExecutor(workers) as pool: sessions = list(pool.map(read_file, map(str, files), chunksize=2))
    else: sessions = [read_file(str(p)) for p in files]
    sessions = sorted((s for s in sessions if s and s["last"][:19] >= since.isoformat()[:19]), key=lambda s: s["last"], reverse=True)
    seen, unique = set(), []
    for s in sessions:                                              # forked sessions end with the same words
        key = (s["title"], s["ask"], s["waiting"], tuple(s["steps"]), tuple(map(tuple, s["left"][-2:])))
        if key not in seen: seen.add(key); unique.append(s)
    repos = []
    if with_git:
        with ThreadPoolExecutor(6) as pool:
            folders = sorted({f for s in unique for f in s["folders"] if os.path.isdir(f)})
            tops = sorted({t for t in pool.map(lambda f: git(f, "rev-parse", "--show-toplevel"), folders) if t})
            repos = [r for r in pool.map(repo_state, tops) if r.get("error") or r["uncommitted"] or r["unsent"] or r["stashes"]]
    hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()[:19]
    for s in unique: s["active"] = s["last"][:19] > hour_ago
    return dict(days=days, read=len(sessions), sessions=unique, repos=repos)

def main():
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--days", type=int, default=14)
    cli.add_argument("--project", help="only sessions whose folder or title contains this")
    cli.add_argument("--session", help="everything found in one session (start of its id)")
    cli.add_argument("--no-git", action="store_true", help="do not look at the Git state of the folders")
    cli.add_argument("--json", action="store_true")
    cli.add_argument("--base", type=Path, default=base, help="Claude Code folder")
    o = cli.parse_args()
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not (o.base / "projects").is_dir(): sys.exit(f"No Claude Code history found in {o.base}")
    r = report(o.base, o.days, min(4, max(1, (os.cpu_count() or 2) // 2)), not (o.no_git or o.session))
    if o.project:
        want = o.project.lower()
        r["sessions"] = [s for s in r["sessions"] if want in (s["title"] + " ".join(s["folders"])).lower()]; r["repos"] = [p for p in r["repos"] if want in p["path"].lower()]
    if o.session: r["sessions"] = [s for s in r["sessions"] if s["id"].startswith(o.session)]
    if o.json: print(json.dumps(r, ensure_ascii=False, indent=1)); return
    def head(s): return "  {}  {}  {}  [{}]".format(s["last"][:10], s["id"][:8], clean(s["title"] or "(no title)", 60), re.split(r"[\\/]", s["folder"].rstrip("/\\"))[-1])
    print(f"LOOSE-ENDS  last {o.days} days, {r['read']} sessions   (read-only)")
    if o.session:
        if not r["sessions"]: sys.exit("No such session in this period: try more --days.")
        for s in r["sessions"]:
            print("\n" + head(s)); print("  Last question:", s["ask"] or "-"); print("  Steps not ticked:", "; ".join(s["steps"]) or "-")
            for day, text in s["left"]: print(f"  {day}  {text}")
        return
    def section(title, rows, limit):
        if not rows: return
        print(f"\n{title} ({len(rows)})")
        for row in rows[:limit]: print(row)
        if len(rows) > limit: print(f"  ... {len(rows) - limit} more: use --project, or --json")
    S = [s for s in r["sessions"] if not s["active"]]; active = len(r["sessions"]) - len(S)
    if active: print(f"{active} session(s) used in the last hour are left out: probably still going.")
    section("YOUR LAST MESSAGE GOT NO ANSWER", [head(s) + f"\n      You: {s['waiting']}" for s in S if s["waiting"]], 12)
    section("THE AGENT ASKED, YOU NEVER ANSWERED", [head(s) + f"\n      {s['ask']}" for s in S if s["ask"]], 15)
    section("GIT WORK NOT SAVED OR NOT SENT, RIGHT NOW", [git_line(p, r["sessions"]) for p in r["repos"]], 25)
    section("PLAN STEPS NEVER TICKED (may be done anyway)", [head(s) + f"\n      {len(s['steps'])} open of {s['plan']}: " + "; ".join(s["steps"][:4]) + ("; ..." if len(s["steps"]) > 4 else "") for s in S if 0 < len(s["steps"]) < s["plan"]], 15)
    untouched = sum(len(s["steps"]) == s["plan"] > 0 for s in S)
    if untouched: print(f"  + {untouched} plans where no step was ever ticked: usually just not kept up to date. See --json.")
    section("SAID TO BE LEFT, IN THE LAST ANSWERS", [head(s) + "".join(f"\n      {t}" for _, t in s["left"][-2:]) + (f"\n      + {len(s['left']) - 2} earlier: --session {s['id'][:8]}" if len(s["left"]) > 2 else "") for s in S if s["left"]], 20)
    print("\nLIMITS\n  Signs, not proof: a later session, or you, may have finished it. French and English only.\n  Only Claude Code sessions still on this computer, and folders that still exist.")

if __name__ == "__main__": main()
