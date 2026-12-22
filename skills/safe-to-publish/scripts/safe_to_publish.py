#!/usr/bin/env python3
"""Look for private things in a Git repository before it goes public: files, whole history, authors, tags.
Read-only, offline. Findings are always shown masked. Exit code: 0 nothing found, 1 something found, 2 error."""
import argparse, bisect, getpass, json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Every pattern starts at a fixed word or at the start of a token, and repeats are bounded: time stays proportional to size.
START = r"(?<![A-Za-z0-9])"
KEYS = [(name, re.compile(rx)) for name, rx in (
    ("private key", r"-----BEGIN (?:[A-Z]{1,12} ){0,3}PRIVATE KEY(?: BLOCK)?-----"),
    ("access key", START + r"(?:sk-(?:ant-|proj-)?[\w-]{20,300}|gh[pousr]_[A-Za-z0-9]{30,300}|github_pat_\w{30,300}|glpat-[\w-]{20,300}|xox[abeprs]-[\w-]{10,300}|npm_[A-Za-z0-9]{30,300}|pypi-[\w-]{30,300}|"
                           r"hf_[A-Za-z0-9]{30,300}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{35}|[sr]k_live_[A-Za-z0-9]{16,300})"),
    ("webhook", r"https://(?:(?:\w{1,10}\.)?discord(?:app)?\.com/api/webhooks/\d{1,30}/[\w-]{20,200}|hooks\.slack\.com/services/[\w/]{20,200})"),
    ("login token", START + r"(?:eyJ[\w-]{10,3000}\.eyJ[\w-]{10,3000}\.[\w-]{10,3000}|[Bb]earer[ \t]{1,4}[\w.~+/-]{20,3000})"),
    ("password in a link", r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{0,20}://([^\s/:@\"'<>{}$]{0,200}):([^\s/:@\"'<>{}$]{3,200})@[\w.-]{1,200}"))]
SECRET = re.compile(r"(?i)(pass(?:word|wd|phrase)|secret(?:[_-]?(?:access[_-]?)?key)?|(?:api|private|encryption|signing)[_-]?key|(?:access|auth|refresh|bot|api|client)[_-]?token|(?<![\w-])token)"
                    r"[\"']?[ \t]{0,40}(?:=>|:=|[:=])[ \t]{0,40}(?:\"([^\"\r\n]{6,300})\"|'([^'\r\n]{6,300})'|([^\s\"'#,;(){}\[\]]{8,300}))")
CONFIG = re.compile(r"(?i)(^|/)(\.env[\w.-]*|\.?(npmrc|netrc|pypirc)|[^/]+\.(env|ya?ml|ini|cfg|conf|toml|properties|tfvars))$")
DEFAULTS = {"postgres", "root", "guest", "admin", "mysql", "minio", "minioadmin", "rabbitmq"}      # what every sample setup uses
FAKE_KEY = re.compile(r"(?i)example|placeholder|xxxx|\*\*\*|\.\.\.")
FAKE_WORDS = {"example", "placeholder", "changeme", "change", "dummy", "your", "sample", "redacted", "none", "null", "true", "false", "string", "required", "undefined", "password", "passwd", "pass", "secret", "token", "hunter2", "todo"}
REFERENCE = re.compile(r"(?i)^[$%<{]|\{\{|process\.env|getenv|environ|^(config|settings|secrets|env|self|this|args|options)\.|^\*+$|^x+$|^(.)\1+$")
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,6}\.[A-Za-z]{2,24}(?![\w-])")
NOT_PRIVATE = re.compile(r"(?i)noreply|no-reply|\[bot\]|^cursoragent@cursor\.com$|@(?:[\w-]+\.)*example\.|@(?:[\w-]+\.)*(?:test|invalid|localhost|local)$|^git@|\.(?:png|jpe?g|gif|svg|webp|js|css|py|md)$")
HOME = re.compile(r"(?:[A-Za-z]:[\\/]{1,4}(?i:users)[\\/]{1,4}|(?<![\w.])/(?:mnt/)?[a-z]/Users/)([\w.-]{1,64})|(?<![\w.])/(?:home|Users)/([\w.-]{1,64})(?=/)")       # "/home/news" alone is a web page
COMMON = {"public", "default", "user", "users", "username", "name", "you", "me", "runner", "runneradmin", "shared", "admin", "administrator", "root", "test", "example", "alice", "bob", "ubuntu", "vscode", "node", "app",
          "youruser", "yourname", "your-name", "your_name", "yourusername", "your-username", "someone", "pi", "git", "vagrant", "jenkins", "circleci", "linuxbrew", "coder", "gitpod", "codespace", "dashboard", "list", "api", "index", "profile", "settings", "login", "new", "edit", "search", "page", "pages", "assets", "static", "news", "..."}
RISKY_FILE = re.compile(r"(?i)^(?!.*\.(?:example|sample|template|dist)$)(?:.*/)?(\.env(\.[\w.-]+)?|id_(rsa|ed25519|ecdsa|dsa)|[^/]+\.(pem|pfx|p12|jks|keystore|kdbx|ppk|ovpn)|credentials(\.json)?|\.netrc|\.npmrc|\.pypirc|[^/]+\.(sqlite3?|db|dmp|har))$")
ORDER = ["private key", "access key", "webhook", "login token", "password in a link", "password or secret", "risky file", "your e-mail", "your word", "home folder", "e-mail"]
MAX = 10_000_000

def mask(kind, text):
    if kind in ("e-mail", "your e-mail"): name, _, host = text.partition("@"); return f"{name[:1]}***@{host}"
    if kind in ("home folder", "your word"): return text[:1] + "***"
    if kind == "private key": return "-----BEGIN ... PRIVATE KEY-----"
    if kind == "password in a link": return text.split("://")[0] + "://***:***@" + text.rsplit("@", 1)[1]
    return "***" if kind == "password or secret" else text[:4] + "***"

def overlaps(spans):
    """A quick test: does (start, end) touch one of these spans?"""
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]: merged[-1][1] = max(b, merged[-1][1])
        else: merged.append([a, b])
    starts = [a for a, _ in merged]
    def test(start, end): i = bisect.bisect_left(starts, end) - 1; return i >= 0 and merged[i][1] > start
    return test

def invented(value): return bool(REFERENCE.search(value)) or bool(FAKE_WORDS & set(re.split(r"[^a-z0-9]+", value.lower())))

class Search:
    def __init__(self, own_emails=(), words=()):
        self.own = {e.lower() for e in own_emails if e}
        self.words = [re.compile(r"(?i)(?<!\w)" + re.escape(w.strip()) + r"(?!\w)") for w in words if w.strip()]
    def named(self, text):
        for rx in self.words:
            for m in rx.finditer(text): yield "your word", m[0], m.start()
    def find(self, text, name="", raw=False):
        """(kind, value, position) for everything private-looking. raw: a binary file, where only sure shapes count."""
        taken = []
        for kind, rx in KEYS:
            for m in rx.finditer(text):
                taken.append(m.span())                                                   # even when invented: "pass@host" is no e-mail
                if FAKE_KEY.search(m[0]) or (kind == "password in a link" and (invented(m[2]) or m[2] == m[1] or m[2].lower() in DEFAULTS)) or (m[0][:6].lower() == "bearer" and invented(m[0][7:])): continue
                yield kind, m[0], m.start()
        inside = overlaps(taken)
        if not raw:
            config = bool(CONFIG.search(name))
            for m in SECRET.finditer(text):
                value = m[2] or m[3] or m[4]
                if invented(value) or inside(*m.span()): continue
                if m[4] and not (config and re.search(r"[\d\W_]", value)): continue      # without quotes: only in settings files
                if " " in value and not config: continue                                 # "Enter your password" is a label
                yield "password or secret", value, m.start()
        for m in EMAIL.finditer(text):
            own = m[0].lower() in self.own
            if not own and (raw or NOT_PRIVATE.search(m[0]) or inside(*m.span())): continue
            taken.append(m.span()); yield "your e-mail" if own else "e-mail", m[0], m.start()
        if not raw:
            for m in HOME.finditer(text):
                who = m[1] or m[2]
                if who.strip(".").lower() not in COMMON | {""}: taken.append(m.span()); yield "home folder", who, m.start()
        inside_any = overlaps(taken)
        for kind, value, at in self.named(text):
            if not inside_any(at, at + 1): yield kind, value, at
    def hide(self, path):
        """A path fit to print: a secret can be in a file name too."""
        for kind, value, _ in sorted(self.find(path), key=lambda f: -len(f[1])):
            path = path.replace(value, mask(kind, value))
        return re.sub(r"[\x00-\x1f\x7f-\x9f]", "?", path)

BASE = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", "-c", "log.showSignature=false", "-c", "log.mailmap=false"]
ENV = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")          # a partial clone must not download anything
ALL = ["--exclude=refs/stash", "--all"]                                         # a stash is never pushed

class GitError(Exception): pass

def git(repo, *args, raw=False, must=False):
    r = subprocess.run([*BASE, "-C", str(repo), *args], capture_output=True, stdin=subprocess.DEVNULL, env=ENV)
    if r.returncode and must: raise GitError(f"git {args[0]} failed: " + r.stderr.decode("utf-8", "replace").strip()[:200])
    out = b"" if r.returncode else r.stdout
    return out if raw else out.decode("utf-8", "replace").strip()

def decode(data):
    """(text, is_binary)"""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")): return data.decode("utf-16", "replace"), False
    head = data[:4000]
    if b"\0" not in data[:8000]: return data.decode("utf-8", "replace"), False
    for part, code in ((head[1::2], "utf-16-le"), (head[0::2], "utf-16-be")):
        if len(part) > 3 and part.count(0) > len(part) * 0.7: return data.decode(code, "replace"), False
    return data.decode("latin-1"), True

def blobs(repo, ids):
    """(id, content or None when too large or absent), one at a time."""
    if not ids: return
    p = subprocess.Popen([*BASE, "-C", str(repo), "cat-file", "--batch-check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV)
    out, _ = p.communicate("\n".join(ids).encode() + b"\n"); keep = []
    for oid, line in zip(ids, out.decode().splitlines()):
        part = line.split()
        if len(part) == 3 and part[1] == "blob" and int(part[2]) <= MAX: keep.append(oid)
        elif len(part) != 3 or part[1] == "blob": yield oid, None
    p = subprocess.Popen([*BASE, "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV)
    for oid in keep:
        p.stdin.write(oid.encode() + b"\n"); p.stdin.flush(); head = p.stdout.readline().split()
        if len(head) != 3: yield oid, None; continue
        size = int(head[2]); data = p.stdout.read(size + 1)
        if len(data) != size + 1: raise GitError("git stopped while reading the history")
        yield oid, data[:-1]
    p.stdin.close(); p.stdout.close(); p.wait()

def scan(repo, search):
    found, skipped, binary, history = {}, {}, {}, {}
    def add(kind, value, place, old=False, oid=None):
        f = found.setdefault((kind, value if kind in ORDER[:6] else value.lower()), dict(kind=kind, shown=search.hide(value) if kind == "risky file" else mask(kind, value), now=[], history=[]))
        spot = f["history" if old else "now"]
        if len(spot) < 1000 and place not in spot:
            spot.append(place)
            if oid: history.setdefault(oid, []).append((spot, place))
    def file(name, data, suffix="", old=False, oid=None):
        text, is_binary = decode(data); shown = search.hide(name)
        if is_binary: binary[shown] = True
        lines = None
        for kind, value, at in search.find(text, name, is_binary):
            if lines is None: lines = [m.start() for m in re.finditer("\n", text)]
            add(kind, value, shown + ("" if is_binary else f":{bisect.bisect_left(lines, at) + 1}") + suffix, old, oid)
    def label(name, place, old=False):
        if RISKY_FILE.search(name): add("risky file", name, place, old)
        for kind, value, _ in search.find(name): add(kind, value, place, old)

    # 1. Files as they are now, except the ones Git ignores.
    listed = lambda *a: {n for n in git(repo, "ls-files", "-z", *a, raw=True, must=True).decode("utf-8", "surrogateescape").split("\0") if n}
    bare = git(repo, "rev-parse", "--is-bare-repository") == "true"          # no files of its own, only history
    tracked, extra = (set(), set()) if bare else (listed("--cached"), listed("--others", "--exclude-standard"))
    for name in sorted(tracked | extra):
        path, clean = Path(repo) / name, name.encode("utf-8", "replace").decode(); suffix = "" if name in tracked else " (not committed yet)"
        if not os.path.lexists(path): continue
        label(clean, search.hide(clean) + suffix)
        try:
            if path.is_symlink() or not path.is_file(): continue
            if path.stat().st_size > MAX: skipped[search.hide(clean)] = "too large"; continue
            file(clean, path.read_bytes(), suffix)
        except OSError: skipped[search.hide(clean)] = "unreadable"

    # 2. Every version of every file that a push could send, read as stored: no diff settings, no text filters.
    has_commits = bool(git(repo, "rev-list", "-n1", *ALL)); missing = 0; names = {}
    if has_commits:
        for line in git(repo, "rev-list", "--objects", "--missing=print", *ALL, raw=True, must=True).decode("utf-8", "replace").split("\n"):
            oid, _, name = line.strip("\r").partition(" ")
            if oid.startswith("?"): missing += 1
            elif name: names.setdefault(oid, name)
        for oid, data in blobs(repo, list(names)):
            if data is None: skipped[search.hide(names[oid])] = "too large or not on this computer"
            else: file(names[oid], data, "", True, oid)
        # One content can have had several names.
        commit = ""
        for line in git(repo, "log", *ALL, "-m", "--no-renames", "--diff-filter=A", "--name-only", "--no-ext-diff", "--format=%x01%h", raw=True, must=True).decode("utf-8", "replace").splitlines():
            if line.startswith("\x01"): commit = line[1:]
            elif line: name = line.strip('"'); label(name, f"{commit} {search.hide(name)}", True)

    # 3. Messages, people, tags and branch names.
    count, authors = 0, set()                                                    # Git text never holds a zero byte: safe as separator
    parts = git(repo, "log", *ALL, "-z", "--format=%h%x00%an%n%cn%x00%ae%n%ce%x00%B", raw=True, must=has_commits).decode("utf-8", "replace").split("\0")
    for commit, people, mails, message in zip(*[iter(parts)] * 4):
        count += 1; authors |= set(people.split("\n")) - {"", "GitHub"}
        for kind, value, _ in search.named(people): add(kind, value, "commit author name", True)
        for mail in set(mails.split("\n")) - {""}:
            if mail.lower() in search.own: add("your e-mail", mail, "commit author address", True)
            elif "@" in mail and not re.search(r"(?i)noreply|\[bot\]|@(?:[\w-]+\.)*example\.", mail): add("e-mail", mail, "commit author address", True)
        for kind, value, _ in search.find(message): add(kind, value, f"{commit} message", True)
    parts = git(repo, "for-each-ref", "--format=%(refname)%00%(taggername) %(taggeremail)%00%(if)%(taggername)%(then)%(contents)%(end)%00", raw=True, must=True).decode("utf-8", "replace").split("\0")
    for ref, tagger, message in zip(*[iter(parts)] * 3):
        ref = ref.strip()
        if ref != "refs/stash":
            for kind, value, _ in search.find("\n".join((ref.replace("/", " "), tagger, message))): add(kind, value, f"tag or branch {search.hide(ref.replace('refs/', '', 1))}", True)
    for remote in git(repo, "remote", "-v").splitlines():
        for kind, value, _ in search.find(remote):
            if kind in ("password in a link", "access key"): add(kind, value, "remote address (stays on this computer)")

    # 4. Say in which commit the first places appeared.
    ask = [oid for oid, places in history.items() if any(spot.index(place) < 4 for spot, place in places)][:80]
    with ThreadPoolExecutor(6) as pool:
        for oid, commit in zip(ask, pool.map(lambda o: git(repo, "log", *ALL, "-m", "--no-renames", f"--find-object={o}", "--format=%h").split("\n")[-1], ask)):
            for spot, place in history[oid]:
                if commit and place in spot: spot[spot.index(place)] = f"{commit} {place}"
    return dict(repo=search.hide(Path(repo).name), files=len(tracked | extra), commits=count, versions=len(names), missing=missing, authors=sorted(mask("your word", a) for a in authors), shallow=git(repo, "rev-parse", "--is-shallow-repository") == "true",
                stash=bool(git(repo, "rev-parse", "-q", "--verify", "refs/stash")), skipped=skipped, binary=sorted(binary), found=sorted(found.values(), key=lambda f: ORDER.index(f["kind"])))

def show(r):
    print(f"SAFE-TO-PUBLISH  {r['repo']}   (read-only, findings masked)\n{r['files']} files now, {r['versions']} stored objects and {r['commits']} commits checked\n")
    shown = {}
    for f in r["found"]:
        shown[f["kind"]] = shown.get(f["kind"], 0) + 1
        if shown[f["kind"]] > 15: continue
        state = "in the files now" + (", and in history" if f["history"] else "") if f["now"] else "ONLY IN HISTORY"
        print(f"{'!' if f['kind'] in ORDER[:8] else ' '} {f['kind']}: {f['shown']}   {state}")
        for title, places in (("now", f["now"]), ("history", f["history"])):
            for p in places[:4]: print(f"      {title}: {p}")
            if len(places) > 4: print(f"      {title}: ... {len(places) - 4} more (--json)")
    for kind, n in shown.items():
        if n > 15: print(f"  {kind}: {n - 15} more values (--json)")
    if not r["found"]: print("Nothing found by these checks. This is not a guarantee.")
    for title, names in (("NOT READ", [f"{n} ({why})" for n, why in r["skipped"].items()]), ("BINARY, searched for keys only: open them yourself", r["binary"])):
        if names: print(f"\n{title} ({len(names)})\n  " + "\n  ".join(names[:12]) + (f"\n  ... {len(names) - 12} more (--json)" if len(names) > 12 else ""))
    if r["authors"]: print(f"\nPUBLIC WITH THE HISTORY: {len(r['authors'])} author name(s), {', '.join(r['authors'][:8])}. Fine if they are public names.")
    if r["missing"]: print(f"\nINCOMPLETE: {r['missing']} stored objects are not on this computer (partial clone) and were not checked.")
    if r["shallow"]: print("\nINCOMPLETE: shallow clone, older commits are not here and were not checked.")
    if r["stash"]: print("\nYour stash was not checked: Git does not push it.")
    print("\nLIMITS\n  Known shapes only. Passwords without quotes are only seen in settings files (.env, yaml, ini, toml...).\n  Pictures, documents and archives are not understood. Old commits stay readable after a file is deleted.\n"
          "  Releases, issues, wiki, build logs, submodules and ignored files are not checked.")

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path("."))
    cli.add_argument("--word", action="append", default=[], help="also look for this: real name, client, private project (repeatable)")
    cli.add_argument("--json", action="store_true")
    o = cli.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if not o.repo.is_dir(): raise GitError(f"Folder not found: {o.repo}")
        git(o.repo, "rev-parse", "--git-dir", must=True)                        # says why when Git refuses
        top = git(o.repo, "rev-parse", "--show-toplevel") or str(o.repo.resolve())
        own = {git(top, "config", "--global", "user.email"), git(top, "config", "user.email")} - {""}
        try: user = getpass.getuser()
        except Exception: user = ""
        # The account name and the home folder name can differ. A name already used as the public author or in the remote is no news.
        public = (git(top, "log", "--all", "--format=%an%n%cn") + "\n" + git(top, "remote", "-v")).lower()
        words = o.word + [w for w in {user, Path.home().name, git(top, "config", "--global", "user.name"), git(top, "config", "user.name")} if len(w) > 3 and w.lower() not in COMMON and w.lower() not in public]
        r = scan(top, Search([e for e in own if "noreply" not in e], words))
    except Exception as e: print(f"Check NOT completed: {e if isinstance(e, GitError) else type(e).__name__}", file=sys.stderr); sys.exit(2)     # never 1: that means "found"
    if o.json: print(json.dumps(r, ensure_ascii=False, indent=1))
    else: show(r)
    sys.exit(1 if r["found"] else 0)

if __name__ == "__main__": main()
