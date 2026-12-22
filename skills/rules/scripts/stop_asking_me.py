#!/usr/bin/env python3
"""Which questions does your AI agent keep asking, and what do you always answer? Read-only."""
import argparse, json, os, re, sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

MIN_QUESTIONS, MIN_AGREEMENT = 5, 0.8

def words(pattern): return re.compile(rf"\b(?:{pattern})\b", re.I)

# First match wins. Guarded topics come first: they are hard to undo or reach other people.
TOPICS = {
    "pay": dict(guarded=True, find=words(r"pay(er|e|ez|ing|ment)?|paie\w*|ach[eè]t\w*|purchas\w*|buy|checkout|passe[rz]? (la|une|cette) commande")),
    "delete": dict(guarded=True, find=words(r"supprim\w*|effac\w*|[ée]cras\w*|nettoy\w*|nettoi\w*|purge\w*|delet\w*|remov\w*|wip(e|ing)|overwrit\w*|clean up|reset|drop(ped|ping)?(?= .{0,20}\b(table|database|base|column|index|schema|collection|stash|branch|commit)s?\b)|rm(?= -| \S*[/.~*])|rmdir|truncat\w*|git clean|forc(e|er|ing|e[- ]push\w*)(?!-)")),
    "security": dict(guarded=True, find=words(r"mots? de passe|passwords?|antivirus|pare-feu|firewall|permissions?|d[ée]sactiv\w*|disabl\w*|sudo")),
    "send": dict(guarded=True, find=words(r"envoi\w*|envoy\w*|send\w*|e-?mails?|reply to|post(e|er|ing)?(?!-)")),
    "publish": dict(guarded=True, find=words(r"publi\w*|pouss\w*|push\w*|releas\w*|en ligne|d[ée]plo\w*|merg\w*|fusionn\w*|PRs?|pull requests?|upload\w*")),
    "install": dict(guarded=True, find=words(r"(d[ée]s|r[ée]|un)?install\w*")),
    "choice": dict(guarded=False, find=words(r"ou|or|(les|la|le)?quel(le)?s?|which|what|how|why|where|who|qu.est-ce que?|que veux|quoi|comment|pourquoi|combien|o[ùu] est|qui")),
    "commit": dict(guarded=False, find=words(r"commit\w*")),
    "fix": dict(guarded=False, find=words(r"corrig\w*|r[ée]par\w*|(?<!-)fix\w*")),
    "test": dict(guarded=False, find=words(r"test\w*|v[ée]rifi\w*|verify|check")),
    "continue": dict(guarded=False, find=words(r"(on|je) passe|je pars|on part|(je|on) lance|(je|on) continue|j.attaque|(je|on) commence|continue|proceed|go ahead|start|phase \d+")),
    "other": dict(guarded=False, find=re.compile("")),
}

YES = re.compile(r"(oui|ouais|ouep|yes|yep|yeah|yup|ok|okay|okey|d.accord|vas[- ]?y|go|sure|parfait|allez|c.est bon|bien s[ûu]r|fais[- ]l[ea]|do it|please do|pas de (souci|probl[èe]me)|no (problem|worries))\b|[👍👌✅]", re.I)
NO = re.compile(r"(non|no|nope|nan|pas|surtout pas|don.?t|do not|stop|attends|wait|laisse|arr[êe]te|annule|cancel|never|jamais)\b|ne \S+ pas\b", re.I)
APPROVAL = words(r"c.est (tr[èe]s )?(bien|bon|parfait)|parfait|that.s (fine|good)|looks good")
# The person already said it in so many words: the best evidence there is.
STOP = re.compile(r"(ne|n.)\s*(me |m.)?(re)?(pose|demande)\w*\s*(plus|pas)\b|arr[êe]te\w* de (me )?(re)?(demander|poser)|sans (me )?(re)?demander|(stop|quit) asking|(don.?t|do not|never) ask|without asking", re.I)
CONDITION = words(r"mais|sauf|sans|par contre|d.abord|avant|seulement|but|except|without|only|first|unless|si|if")

NEGATION = words(r"ne \S+ pas|n.\w+ pas|pas|not|don.?t|never|jamais|rien|stop|wait|hold on|cancel|non|no|nope|nan|arr[êe]te\w*|attends|annul\w*|laisse|later|tomorrow|plus tard|demain")

def topic_of(question): return next(name for name, t in TOPICS.items() if t["find"].search(question))

def reply_kind(reply, question):
    """yes, yes_but (with a condition), no, or other. When in doubt: other."""
    text = reply.strip().strip("\"'«»* ").lower()
    if not text or "?" in text: return "other"               # a question back is not an answer
    if YES.match(text): return "yes_but" if CONDITION.search(text) or NEGATION.search(YES.sub("", text)) or len(text) > 60 else "yes"      # "oui, ne pousse pas"
    # "non, A c'est bien" corrects a detail and agrees: unclear.
    if NO.match(text): return "other" if APPROVAL.search(text) else "no"
    # "Je pars sur X ?" -> "Pars dessus": the reply starts with the question's own verb.
    first = re.match(r"[^\W\d_]{4,}", text)
    if first and len(text) <= 90 and any(w[:4] == first[0][:4] for w in re.findall(r"[^\W\d_]{4,}", question.lower())):
        return "yes_but" if CONDITION.search(text) or NEGATION.search(text) else "yes"
    return "other"

# ---------- text ----------
KEYWORD = r"(?:pass(?:word|wd|phrase)|pwd|mots? de passe|mdp|secret|token|jeton|credential|(?:api|access|private|encryption|signing|master|auth|account)[_-]?key|cl[ée] (?:api|secr[èe]te|priv[ée]e)|(?<![a-z])pass(?![\w-]))"
VALUE = r"(?!\*\*\*)(?:\\?\"[^\"\r\n]*\"?|\\?'[^'\r\n]*'?|[^\s\"'&;]+)"
SECRETS = [      # each starts at a fixed word and has bounded repeats, so long lines stay quick
    (re.compile(r"-----BEGIN[^-\r\n]{0,60}PRIVATE KEY[^-\r\n]{0,20}-----.*?(-----END[^-\r\n]{0,60}-----|$(?![\s\S]))", re.S), "***"),
    (re.compile(r"(://[^\s/:@]{0,200}:)[^\s/]{1,300}@"), r"\1***@"),
    (re.compile(r"(hooks\.slack\.com/services/|discord(?:app)?\.com/api/webhooks/)[\w/-]{10,300}"), r"\1***"),
    (re.compile(r"(?i)(\bauthorization\\?[\"']?\s{0,5}[:=]\s{0,5}[\"']?(?:(?:bearer|basic|token|digest)\s{1,5})?)" + VALUE), r"\1***"),
    (re.compile(r"(\s-u\s{0,5}[\"']?[^\s:\"']{1,100}:)" + VALUE), r"\1***"),                       # curl -u name:password
    (re.compile(r"(?i)(\b(?:mysql\w{0,10}|mariadb)\b[^\n|;&]{0,200}?\s-p)" + VALUE), r"\1***"),
    (re.compile(r"(?i)(\b(?:sshpass|docker\s{1,5}login\b[^\n|;&]{0,200}?)\s{1,5}-p\s{0,5})" + VALUE), r"\1***"),
    (re.compile(r"(?i)(ConvertTo-SecureString(?:\s{1,5}-\w{1,20}){0,3}\s{1,5})" + VALUE), r"\1***"),
    (re.compile(r"(?<![\w.-])([\w.-]{1,64}:)[^\s\"']{1,200}(?=[\"']?\s{0,5}\|\s{0,5}(?:sudo\s{1,5})?chpasswd)"), r"\1***"),
    (re.compile(r"(?<![A-Za-z0-9])(sk-|gh[pousr]_|github_pat_|glpat-|xox[abeprs]-|npm_|pypi-|hf_|AKIA|ASIA|AIza|eyJ|[sr]k_live_|ya29\.|SG\.|shp[a-z]{2}_|dop_v1_)[\w\-.]{12,}"), "***"),
    (re.compile(r"(?i)\b(bearer|basic)\s{1,5}(?=\S{0,200}[\d=+]|\S{16})[\w\-.=+/~]{6,}"), r"\1 ***"),
    (re.compile(r"(?i)(" + KEYWORD + r"[\w-]{0,200}\\?[\"']?\s{0,20}(?:=>|:=|[=:])\s{0,20})" + VALUE), r"\1***"),
    (re.compile(r"(?i)(" + KEYWORD + r"\s{1,5}(?:is|est)\s{1,5}:?\s{0,5})(?=\S{0,200}\d)" + VALUE), r"\1***"),
    (re.compile(r"(?i)((?<![\w-])--?[\w-]{0,60}?" + KEYWORD + r"[\w-]{0,60}\s{1,5})" + VALUE), r"\1***"),
    # Long random-looking strings: mixed case and digits, no path separator.
    (re.compile(r"(?<![\w/\\.-])(?=[\w-]*[a-z])(?=[\w-]*[A-Z])(?=[\w-]*\d)[\w-]{32,}"), "***"),
]

def short(text, limit):
    for pattern, replacement in SECRETS: text = pattern.sub(replacement, text)
    text = re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 3] + "..."

def closing_question(text):
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    if not lines: return None
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", lines[-1])
    line = re.sub(r"[*_`]{1,3}(?=\S)|(?<=\S)[*_`]{1,3}", "", line).strip()
    if not line.endswith(("?", "？")): return None
    return re.split(r"(?<=[.!?…:])\s+", line)[-1].lstrip("-> ").strip()

NOT_A_PERSON = ("<", "[Request interrupted", "This session is being continued", "Another Claude session", "Base directory for this skill", "Caveat:")

def person_text(row):
    if row.get("isMeta") or row.get("isSidechain") or row.get("isCompactSummary"): return None
    content = row["message"].get("content")
    if isinstance(content, list): content = "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(content, str): return None
    content = re.sub(r"<system-reminder>.*?</system-reminder>", "", content, flags=re.S).strip()
    return content if content and not content.startswith(NOT_A_PERSON) else None

# ---------- history ----------
ROW = re.compile(r'"type":\s*"(?:assistant|user)"')

def sound(row):
    """Blank out anything of an unexpected shape, so that one odd line cannot stop the report."""
    if not isinstance(row, dict): return None
    for key in ("timestamp", "cwd", "sessionId", "uuid", "type", "customTitle", "aiTitle"):
        if not isinstance(row.get(key, ""), str): row[key] = ""
    try: known = datetime.fromisoformat(row.get("timestamp", "").replace("Z", "+00:00")).year > 2000
    except ValueError: known = False
    if not known: row["timestamp"] = ""
    message = row["message"] = row["message"] if isinstance(row.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list): message["content"] = [b for b in content if isinstance(b, dict) and all(isinstance(b.get(k, ""), str) for k in ("type", "text", "name", "id", "tool_use_id"))]
    elif not isinstance(content, str): message["content"] = ""
    return row

def read_file(job):
    path, since = job
    found, messages, bad, question = [], [], 0, None
    try: handle = open(path, encoding="utf-8", errors="replace")
    except OSError: return [], [], 1
    with handle:
        for line in handle:
            if not ROW.search(line): continue
            box = '"answers"' in line
            if '"tool_result"' in line and not box: continue
            try: row = sound(json.loads(line))
            except (ValueError, RecursionError): bad += 1; continue
            if not row or not row["timestamp"]: continue
            when, uid, project = str(row.get("timestamp") or ""), str(row.get("uuid") or ""), re.split(r"[\\/]", str(row.get("cwd") or "").rstrip("\\/"))[-1]
            if row.get("type") == "assistant":
                if row.get("isSidechain"): continue
                for b in row["message"].get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "text" and str(b.get("text", "")).strip(): question = closing_question(b["text"])
                continue
            result = row.get("toolUseResult")
            if box and isinstance(result, dict) and isinstance(result.get("answers"), dict) and not row.get("isSidechain"):
                for n, (q, a) in enumerate(result["answers"].items()):
                    if when >= since: messages.append((f"{uid}/{n}", when)); found.append((f"{uid}/{n}", when, project, str(q), str(a)))
                continue
            reply = person_text(row)
            if reply is None: continue
            if when >= since:
                messages.append((uid, when))
                if question: found.append((uid, when, project, question, reply))
            question = None
    return found, messages, bad

def parse_since(text):
    try: return datetime.strptime(text, "%Y-%m-%d").astimezone()
    except ValueError: raise ValueError(f"Use YYYY-MM-DD, not '{text}'.") from None

def advise(name, counts):
    clear = counts["yes"] + counts["yes_but"] + counts["no"]
    if sum(counts.values()) < MIN_QUESTIONS: return "too few"
    if TOPICS[name]["guarded"]: return "ask once"
    if name in ("other", "choice"): return "read them"
    # Mostly unclear answers mean the question was useful.
    return "rule" if clear * 2 >= sum(counts.values()) and counts["yes"] + counts["yes_but"] >= MIN_AGREEMENT * clear else "keep asking"

def report(history, since, workers=1, examples=12):
    since_text = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    files = [p for p in Path(history).rglob("*.jsonl") if "subagents" not in p.parts and p.stat().st_mtime >= since.timestamp()]
    files.sort(key=lambda p: -p.stat().st_size)
    jobs = [(str(p), since_text) for p in files]
    if workers > 1 and sum(p.stat().st_size for p in files) > 30_000_000:
        with ProcessPoolExecutor(workers) as pool: parts = list(pool.map(read_file, jobs, chunksize=2))
    else: parts = [read_file(j) for j in jobs]
    # Resumed and forked sessions repeat old lines, sometimes under new ids but always with the same time.
    asked, messages = {}, {}
    for found, seen, _ in parts:
        for uid, when, project, q, a in found: asked.setdefault((when, q) if when else uid, (when, project, q, a))
        for uid, when in seen: messages.setdefault((when, uid.partition("/")[2]) if when else uid, when)
    groups, week_questions = {}, Counter()
    monday = lambda when: (lambda d: (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d"))(datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone())
    for when, project, q, a in asked.values():
        groups.setdefault(topic_of(q), []).append(dict(when=when[:10], project=short(project, 60), question=short(q, 200), reply=short(a, 120), kind=reply_kind(a, q)))
        week_questions[monday(when)] += 1
    week_messages = Counter(monday(when) for when in messages.values() if when)
    stop = sorted((dict(when=when[:10], project=short(project, 60), topic=topic_of(q), question=short(q, 200), reply=short(a, 200)) for when, project, q, a in asked.values() if STOP.search(a)), key=lambda e: e["when"], reverse=True)
    start = min((w for w in messages.values() if w), default="")
    def partial(week):
        monday_date = datetime.strptime(week, "%Y-%m-%d").astimezone()
        begun = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone()
        return begun.date() > monday_date.date() or monday_date + timedelta(days=7) > datetime.now().astimezone()
    topics = []
    for name, rows in groups.items():
        counts = Counter(yes=0, yes_but=0, no=0, other=0); counts.update(r["kind"] for r in rows)
        rows.sort(key=lambda r: r["when"], reverse=True)
        rows.sort(key=lambda r: ("no", "yes_but", "other", "yes").index(r["kind"]))
        # Every no and every condition is kept, then a few of the rest.
        exceptions = [r for r in rows if r["kind"] in ("no", "yes_but")]
        rest = [r for r in rows if r["kind"] not in ("no", "yes_but")]
        topics.append(dict(topic=name, guarded=TOPICS[name]["guarded"], asked=len(rows), **counts, advice=advise(name, counts),
                           projects=len({r["project"] for r in rows}), examples=exceptions + rest[-examples:]))
    order = ("rule", "ask once", "read them", "keep asking", "too few")
    topics.sort(key=lambda t: (order.index(t["advice"]), -t["asked"]))
    return dict(since=since.strftime("%Y-%m-%d"), messages=len(messages), questions=len(asked), unreadable_lines=sum(p[2] for p in parts),
                oldest=start[:10] or None,
                weeks=[dict(week=w, messages=n, questions=week_questions[w], per_100=round(100 * week_questions[w] / n), partial=partial(w)) for w, n in sorted(week_messages.items())], asked_to_stop=stop, topics=topics)

ADVICE = {"rule": "worth a rule", "ask once": "hard to undo: at most 'ask once for everything'", "read them": "mixed: read them",
          "keep asking": "your answers vary: keep asking", "too few": "too few to judge"}

def main():
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--days", type=lambda n: max(0, min(int(n), 3650)), default=30, help="how far back to look (default 30)")
    cli.add_argument("--since", help="start date, YYYY-MM-DD")
    cli.add_argument("--topic", choices=list(TOPICS), help="show the questions and answers of one topic")
    cli.add_argument("--json", action="store_true")
    cli.add_argument("--history", type=Path, default=base / "projects", help="history folder")
    o = cli.parse_args()
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try: since = parse_since(o.since) if o.since else datetime.now().astimezone() - timedelta(days=o.days)
    except ValueError as e: cli.error(str(e))
    if not o.history.is_dir(): sys.exit(f"No Claude Code history found in {o.history}")
    r = report(o.history, since, workers=min(4, max(1, (os.cpu_count() or 2) // 2)), examples=30 if o.topic else 5)
    if o.topic: r["topics"] = [t for t in r["topics"] if t["topic"] == o.topic]
    if o.json: print(json.dumps(r, indent=1, ensure_ascii=False)); return
    print(f"STOP-ASKING-ME  since {r['since']}   (read-only)")
    print(f"\n{r['questions']} of your {r['messages']} messages answered a question from the agent.")
    if not o.topic:
        if r["asked_to_stop"]:
            print(f"\nYOU ALREADY SAID TO STOP ASKING ({len(r['asked_to_stop'])})")
            for e in r["asked_to_stop"][:10]: print(f"  {e['when']} {e['project']} [{e['topic']}]\n      Q: {e['question']}\n      A: {e['reply']}")
        print("\nPER WEEK (questions per 100 messages)")
        for w in r["weeks"]: print(f"  {w['week']}  {w['per_100']:>3}   ({w['questions']} of {w['messages']}){'  partial week' if w['partial'] else ''}")
        print("\nTOPICS                asked   yes  yes,but   no  other")
        for t in r["topics"]: print(f"  {'!' if t['guarded'] else ' '} {t['topic']:<16}{t['asked']:>6}{t['yes']:>6}{t['yes_but']:>9}{t['no']:>5}{t['other']:>7}   {ADVICE[t['advice']]}")
        print("\nQuestions and answers: --topic NAME.  '!' = hard to undo or reaches other people.")
    for t in r["topics"] if o.topic else []:
        print(f"\n{t['topic'].upper()}: asked {t['asked']} times in {t['projects']} projects, {ADVICE[t['advice']]}")
        for e in t["examples"]: print(f"  [{e['kind']}] {e['when']} {e['project']}\n      Q: {e['question']}\n      A: {e['reply']}")
    print("\nLIMITS")
    if r["oldest"]: print(f"  Oldest message read: {r['oldest']}. Claude Code deletes old history.")
    if r["unreadable_lines"]: print(f"  {r['unreadable_lines']} unreadable lines skipped.")
    print("  French and English only. Topics and yes/no are guessed from words: read the answers before writing a rule.")

if __name__ == "__main__": main()
