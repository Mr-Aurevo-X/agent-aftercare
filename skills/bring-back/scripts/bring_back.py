#!/usr/bin/env python3
"""Find earlier versions of files Claude Code edited or created, from its local history.
Never overwrites: --save only writes to a path that does not exist yet."""
import argparse, difflib, hashlib, json, os, re, sys, tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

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

def mask(text):
    for pattern, replacement in SECRETS: text = pattern.sub(replacement, text)
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)

def norm(path):
    path = str(path).replace("\\", "/")
    if os.name == "nt": path = re.sub(r"^/([a-zA-Z])(?=/)", r"\1:", path)
    return path.lower() if re.match(r"^[a-zA-Z]:", path) else path

def absolute(path): return bool(re.match(r"^([a-zA-Z]:)?[\\/]", path))

def digest(data): return hashlib.sha1(data.replace(b"\r\n", b"\n")).hexdigest()

def backups(value, name=None):
    """Every {backupFileName, realParentDir} entry, wherever this Claude Code version puts it."""
    if isinstance(value, dict):
        if "backupFileName" in value: yield name, value
        else:
            for key, inner in value.items():
                yield from backups(inner, value.get("trackingPath") or value.get("filePath") or key)
    elif isinstance(value, list):
        for inner in value: yield from backups(inner, name)

def read_file(job):
    """Versions as (path, when, sha, size, kind, place). Contents stay on disk: place says where."""
    path, copies = job
    out, offset = [], 0
    try: handle = open(path, "rb")
    except OSError: return out
    session, home = Path(path).stem, None
    with handle:
        for line in handle:
            start, offset = offset, offset + len(line)
            if home is None and b'"cwd":' in line:
                m = re.search(rb'"cwd":\s*("(?:[^"\\]|\\.){1,1000}")', line)
                if m: home = json.loads(m[1])
            if b'"originalFile"' not in line and b'"file-history-' not in line: continue
            try: row = json.loads(line)
            except (ValueError, RecursionError): continue
            if not isinstance(row, dict): continue
            if str(row.get("type", "")).startswith("file-history-"):
                owner = str(row.get("sessionId") or session)
                for name, b in backups(row):
                    if not isinstance(b["backupFileName"], str) or not b["backupFileName"] or not isinstance(name, str) or not name: continue
                    copy = Path(copies) / owner / Path(b["backupFileName"]).name
                    try: data = copy.read_bytes()
                    except OSError: continue
                    parent = b.get("realParentDir")
                    if not isinstance(parent, str) or not parent: parent = None
                    if not parent and not absolute(name) and home: name = home.rstrip("\\/") + ("\\" if "\\" in home else "/") + name
                    full = str(parent).rstrip("\\/") + ("\\" if "\\" in str(parent) else "/") + re.split(r"[\\/]", name)[-1] if parent else name
                    out.append((full, str(b.get("backupTime") or ""), digest(data), len(data), "exact copy", ("copy", str(copy))))
                continue
            result = row.get("toolUseResult")
            if not isinstance(result, dict) or not isinstance(result.get("filePath"), str): continue
            for field, kind in (("originalFile", "before an edit"), ("content", "written by the agent")):
                if isinstance(result.get(field), str):
                    data = result[field].encode("utf-8", "surrogatepass")
                    out.append((result["filePath"], str(row.get("timestamp") or ""), digest(data), len(data), kind, ("line", path, start, field)))
    return out

def content(place):
    if place[0] == "copy": return Path(place[1]).read_bytes()
    with open(place[1], "rb") as f:
        f.seek(place[2]); return json.loads(f.readline())["toolUseResult"][place[3]].encode("utf-8", "surrogatepass")

def collect(base, since, workers=1):
    files = [p for p in (Path(base) / "projects").rglob("*.jsonl") if p.stat().st_mtime >= since.timestamp()]
    files.sort(key=lambda p: -p.stat().st_size)
    jobs = [(str(p), str(Path(base) / "file-history")) for p in files]
    if workers > 1 and sum(p.stat().st_size for p in files) > 30_000_000:
        with ProcessPoolExecutor(workers) as pool: parts = list(pool.map(read_file, jobs, chunksize=2))
    else: parts = [read_file(j) for j in jobs]
    found = {}
    for full, when, sha, size, kind, place in (v for part in parts for v in part):
        f = found.setdefault(norm(full), dict(path=full, versions={}))
        old = f["versions"].get(sha)
        # Same content seen twice: keep the first date, prefer the exact copy.
        if old is None: f["versions"][sha] = dict(id=hashlib.sha1((norm(full) + sha).encode()).hexdigest()[:8], when=when, size=size, kind=kind, place=place, sha=sha)
        else:
            if when and when < old["when"]: old["when"] = when
            if kind == "exact copy": old.update(kind=kind, place=place, size=size)
    for f in found.values():
        f["versions"] = sorted(f["versions"].values(), key=lambda v: v["when"], reverse=True)
        f["known"] = absolute(f["path"])                              # a bare "src/a.py" could be in any folder
        try: now = digest(Path(f["path"]).read_bytes()) if f["known"] else None
        except (OSError, ValueError): now = None
        f["missing"] = f["known"] and not os.path.lexists(f["path"])
        for v in f["versions"]: v["current"] = v["sha"] == now
    return found

def is_temp(path):
    p = norm(path)
    return p.startswith((norm(tempfile.gettempdir()) + "/", "/tmp/", "/private/tmp/", "/var/folders/")) or "/appdata/local/temp/" in p or "/scratchpad/" in p

def local(when):
    try:
        date = datetime.fromisoformat(when.replace("Z", "+00:00"))
        return date.astimezone().strftime("%Y-%m-%d %H:%M") if date.year > 2000 else "date unknown"
    except (ValueError, OSError, OverflowError): return "date unknown"

def refuse(target):
    """Why this name is not a plain new file, or None. On Windows "a:b" hides data inside file a, and NUL swallows it."""
    if os.path.lexists(target): return f"Already exists, nothing written: {target}"
    if not target.parent.is_dir(): return f"Folder not found: {target.parent}"
    if os.name == "nt" and (re.search(r'[:<>"|?*]', target.name) or re.match(r"(?i)(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3])\s*(\.|$)", target.name)):
        return f"Not a usable file name on Windows, nothing written: {target.name}"

def main():
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", nargs="?", help="part of a file name or path; without it, lists files that no longer exist")
    cli.add_argument("--days", type=lambda n: max(0, min(int(n), 3650)), default=30)
    cli.add_argument("--show", metavar="ID", help="what changed between this version and the file now")
    cli.add_argument("--save", metavar="ID", help="write this version to the path given with --to")
    cli.add_argument("--to", type=Path, help="new file; must not exist")
    cli.add_argument("--base", type=Path, default=base, help="Claude Code folder")
    o = cli.parse_args()
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if bool(o.save) != bool(o.to): cli.error("--save and --to go together")
    if not (o.base / "projects").is_dir(): sys.exit(f"No Claude Code history found in {o.base}")
    found = collect(o.base, datetime.now() - timedelta(days=o.days), min(4, max(1, (os.cpu_count() or 2) // 2)))
    if o.show or o.save:
        wanted = o.show or o.save
        match = [(f, v) for f in found.values() for v in f["versions"] if v["id"] == wanted]
        if not match: sys.exit(f"No version '{wanted}'. List them first.")
        f, v = match[0]; data = content(v["place"])
        if o.save:
            o.to = Path(os.path.abspath(o.to))
            problem = refuse(o.to)
            if problem: sys.exit(problem)
            try:
                with open(o.to, "xb") as out: out.write(data)       # x: fails if the file exists
            except FileExistsError: sys.exit(f"Already exists, nothing written: {o.to}")
            except OSError as e: sys.exit(f"Could not write {o.to}: {e.strerror}")
            if o.to.read_bytes() != data: sys.exit(f"The saved file does not match: do not rely on {o.to}")
            print(f"Saved and checked: {len(data)} bytes in {o.to}\nVersion of {f['path']} from {local(v['when'])} ({v['kind']})."); return
        try: now = Path(f["path"]).read_bytes()
        except OSError: now = b""
        if b"\0" in data[:8000] or b"\0" in now[:8000]: print(f"Binary file: {len(data)} bytes then, {len(now)} now."); return
        lines = lambda b: mask(b.decode("utf-8", "replace").replace("\r\n", "\n")).splitlines()
        if digest(data) == digest(now): print("Same as the file now." + ("" if data == now else " Only the line endings differ.")); return
        diff = list(difflib.unified_diff(lines(data), lines(now), f"{local(v['when'])}", "now" if not f["missing"] else "now (file missing)", lineterm="", n=2))
        gone, new = (sum(d.startswith(c) for d in diff[2:]) for c in "-+")
        if diff: print(f"Only in this version: {gone} lines (-). Only in the file now: {new} lines (+).\n")
        print("\n".join(diff[:200]) or "DIFFERENT from the file now, but only in hidden values (a password, a key) or in the final line break.")
        if len(diff) > 200: print(f"... {len(diff) - 200} more lines")
        return
    if o.name: files = [f for f in found.values() if norm(o.name).lower() in norm(f["path"]).lower()]
    else: files = [f for f in found.values() if f["missing"] and not is_temp(f["path"])]
    files.sort(key=lambda f: (re.split(r"[\\/]", f["path"])[-1].lower() != norm(o.name or "").lower(), [-ord(c) for c in f["versions"][0]["when"]]))
    print(f"BRING-BACK  last {o.days} days   (nothing is changed, times are local)\n")
    print(f"{len(files)} file(s) " + (f"matching '{o.name}'" if o.name else "that Claude Code knew and that no longer exist"))
    for f in files[:15 if o.name else 40]:
        print(f"\n{f['path']}{'   MISSING' if f['missing'] else '' if f['known'] else '   (folder unknown)'}")
        shown = f["versions"][:12 if o.name else 1]
        for v in shown: print(f"  {v['id']}  {local(v['when'])}  {v['size']:>9} bytes  {v['kind']}{'  = file now' if v['current'] else ''}")
        if len(f["versions"]) > len(shown): print(f"  ... {len(f['versions']) - len(shown)} older")
    if len(files) > (15 if o.name else 40): print(f"\n... {len(files) - (15 if o.name else 40)} more files: give a longer name")
    print("\nLIMITS\n  The date is when the copy was made, usually just before the next edit.\n  Only files Claude Code edited or wrote with its own tools. Not files changed by a command, a script or you.\n"
          "  'exact copy' is byte for byte; the others are text, so line endings or encoding can differ.\n  A missing file may have been moved, renamed or dropped on purpose.")

if __name__ == "__main__": main()
