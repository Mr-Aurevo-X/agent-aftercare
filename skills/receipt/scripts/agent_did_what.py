#!/usr/bin/env python3
"""What did the AI agent do to this computer? Reads Claude Code's local history. Read-only."""
import argparse, json, os, re, sys, tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

KINDS = {"risky": "RISKY COMMANDS", "installed": "SOFTWARE INSTALLED", "removed": "SOFTWARE REMOVED",
         "settings": "SETTINGS CHANGED", "files": "FILES WRITTEN OUTSIDE THE PROJECT",
         "deleted": "DELETED OUTSIDE THE PROJECT", "online": "SENT ONLINE"}
SHELLS = ("Bash", "PowerShell")
WRITERS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}

# ---------- text safety ----------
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
    (re.compile(r"(?i)((?<![\w-])--?[\w-]{0,60}?" + KEYWORD + r"[\w-]{0,60}\s{1,5})(?![=:])" + VALUE), r"\1***"),
    (re.compile(r"(?i)(" + KEYWORD + r"[\w-]{0,60}\s{1,5})(?![=:])" + VALUE), r"\1***"),     # commands: a value can just follow the name
    # Long random-looking strings: mixed case and digits, no path separator.
    (re.compile(r"(?<![\w/\\.-])(?=[\w-]*[a-z])(?=[\w-]*[A-Z])(?=[\w-]*\d)[\w-]{32,}"), "***"),
]

def mask(text):
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text

def short(text, limit=150):
    text = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", mask(text)).strip()   # also stops terminal escape codes
    return text if len(text) <= limit else text[:limit - 3] + "..."

# ---------- paths ----------
def norm(path):
    path = path.strip().replace("\\", "/")
    path = re.sub(r"^(~|\$HOME|\$\{HOME\}|\$env:USERPROFILE|%USERPROFILE%)(?=/|$)", lambda _: str(Path.home()).replace("\\", "/"), path, flags=re.I)
    path = re.sub(r"^/([a-zA-Z])(?=/|$)", r"\1:", path) if os.name == "nt" else path
    absolute = path.startswith("/")
    parts = []
    for part in path.split("/"):
        if part == ".." and parts: parts.pop()
        elif part not in ("", ".", ".."): parts.append(part)
    path = ("/" if absolute else "") + "/".join(parts)
    return path.lower() if re.match(r"^[a-zA-Z]:", path) else path

def inside(path, folder): return path == folder or path.startswith(folder.rstrip("/") + "/")
def is_absolute(path): return bool(re.match(r"^(/|[a-zA-Z]:)", path))

HOME = norm(str(Path.home()))
TEMP = [norm(tempfile.gettempdir()), "/tmp", "/var/tmp", "/private/tmp", "/var/folders", "/dev", "c:/tmp", "c:/temp"]
IMPORTANT = re.compile(r"(/\.ssh/|/\.aws/|/\.gnupg/|/\.(bashrc|zshrc|profile|bash_profile|zprofile|gitconfig|npmrc|netrc)$"
                       r"|_profile\.ps1$|/drivers/etc/hosts$|^/etc/|/start menu/programs/startup/|/\.claude/(settings|claude\.md|hooks/)|/launchagents/)", re.I)

def outside(path, projects):
    """True when the path is known and is neither temporary nor in one of the session's folders."""
    if not is_absolute(path) or "$" in path or "/appdata/local/temp/" in path: return False
    if inside(path, HOME + "/.claude/projects"): return False      # Claude's own notes
    # A session opened in the home folder or a drive root does not make everything 'the project'.
    real = [p for p in projects if p and p != HOME and not re.match(r"^(/|[a-z]:)$", p)]
    return not any(inside(path, p) for p in real + TEMP)

# ---------- splitting commands ----------
def drop_heredocs(text):
    text = re.sub(r"@(['\"])[ \t]*\r?\n.*?\r?\n\1@", "''", text, flags=re.S)
    lines, out, waiting = text.split("\n"), [], []
    for line in lines:
        if waiting:
            if line.strip() == waiting[0]: waiting.pop(0)
            continue
        out.append(line)
        waiting = [m[1] for m in re.findall(r"(?<!<)<<-?\s*(['\"\\]?)([A-Za-z_]\w*)", line)]
    return "\n".join(out)

def split_commands(text, powershell=False):
    """Yields (words, redirect targets, came through a pipe). Quoted text stays one word."""
    text = drop_heredocs(text)
    escape = "`" if powershell else "\\"
    commands, words, redirects = [], [], []
    word, started, piped, to_file = "", False, False, False
    def end_word():
        nonlocal word, started, to_file
        if started:
            (redirects if to_file else words).append(word); to_file = False
        word, started = "", False
    def end_command(next_piped=False):
        nonlocal words, redirects, piped, to_file
        end_word()
        if words or redirects: commands.append((words, redirects, piped))
        words, redirects, piped, to_file = [], [], next_piped, False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == escape and i + 1 < n:
            # In Bash, C:\x is usually a path typed by mistake: keep the backslash there.
            if text[i + 1] in "\r\n": i += 2; continue
            word += text[i + 1] if powershell or not text[i + 1].isalnum() else c + text[i + 1]
            started = True; i += 2; continue
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                if c == '"' and text[j] == escape and j + 1 < n and text[j + 1] in '"$`\\': j += 1
                word += text[j]; j += 1
            started = True; i = j + 1; continue
        if c == "#" and not started:
            while i < n and text[i] != "\n": i += 1
            continue
        if c in " \t\r": end_word()
        elif c in ";\n()": end_command()
        elif c in "{}" and not started and (i + 1 == n or text[i + 1] in " \t\r\n;)}"): end_command()
        elif c == "|":
            double = text[i + 1:i + 2] == "|"
            end_command(not double); i += double
        elif c == "&":
            if text[i + 1:i + 2] == ">": pass
            elif text[i + 1:i + 2] == "&": end_command(); i += 1
            elif started or words: end_command()
        elif c == "<":                         # input file: neither a word nor a change
            end_word(); i += 1
            while i < n and text[i] in "<& \t": i += 1
            while i < n and text[i] not in " \t\r\n;|&()<>": i += 1
            continue
        elif c == ">":
            if word in ("1", "2", "*"): word, started = "", False
            end_word()
            if text[i + 1:i + 2] == ">": i += 1
            if text[i + 1:i + 2] == "&": i += 2   # 2>&1
            else: to_file = True
        else: word += c; started = True
        i += 1
    end_command()
    return commands

WRAPPERS = {"sudo", "time", "nohup", "command", "exec", "env", "then", "do", "else", "!", "if", "while", "call", "try"}

def unwrap(words):
    words = list(words)
    while words:
        w = words[0]
        if re.match(r"^\w+=", w) or w.lower() in WRAPPERS: words.pop(0)
        elif w.startswith("$") and len(words) > 1 and words[1] == "=": words = words[2:]
        elif w == "timeout" and len(words) > 1:
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^\d", words[0])): words.pop(0)
        elif words[0] == "sudo": words.pop(0)
        else: break
    return words

# ---------- meaning of commands ----------
INSTALLERS = {  # name: (install verbs, remove verbs, undo prefix, flag required for a system-wide effect)
    "winget": ({"install", "add"}, {"uninstall", "remove", "rm"}, "winget uninstall", None),
    "choco": ({"install"}, {"uninstall"}, "choco uninstall", None),
    "scoop": ({"install"}, {"uninstall"}, "scoop uninstall", None),
    "brew": ({"install"}, {"uninstall", "remove", "rm"}, "brew uninstall", None),
    "apt": ({"install"}, {"remove", "purge"}, "sudo apt remove", None),
    "apt-get": ({"install"}, {"remove", "purge"}, "sudo apt-get remove", None),
    "dnf": ({"install"}, {"remove"}, "sudo dnf remove", None),
    "snap": ({"install"}, {"remove"}, "sudo snap remove", None),
    "npm": ({"install", "i", "add"}, {"uninstall", "remove", "rm", "un"}, "npm uninstall -g", ("-g", "--global")),
    "pnpm": ({"add", "install", "i"}, {"remove", "rm"}, "pnpm remove -g", ("-g", "--global")),
    "bun": ({"add", "install", "i"}, {"remove", "rm"}, "bun remove -g", ("-g", "--global")),
    "pip": ({"install"}, {"uninstall"}, "pip uninstall", None),
    "pipx": ({"install"}, {"uninstall"}, "pipx uninstall", None),
    "cargo": ({"install"}, {"uninstall"}, "cargo uninstall", None),
    "install-module": (None, None, "Uninstall-Module", None),
    "uninstall-module": (None, None, None, None),
}
# Options followed by a value that is not a package name.
VALUE_OPTIONS = {"-r", "--requirement", "-c", "--constraint", "-t", "--target", "-i", "--index-url", "--extra-index-url", "-s", "--source",
                 "-v", "--version", "--scope", "-l", "--location", "--locale", "--prefix", "--root", "--path", "--git", "--features", "--registry",
                 "--architecture", "--override", "--log", "-scope", "-repository", "-requiredversion", "-minimumversion", "--tag", "--branch"}
NAME_OPTIONS = {"--id", "--name", "-name", "-q", "--query"}
NO_EFFECT = {"--help", "-h", "/?", "--version", "--dry-run", "-whatif", "--whatif", "-n"}

def positional(words):
    out, i = [], 0
    while i < len(words):
        w = words[i].lower()
        if w in NAME_OPTIONS: pass
        elif w in VALUE_OPTIONS: i += 1
        elif not w.startswith("-"): out.append(words[i])
        i += 1
    return out

def action(kind, what, undo=None, risky=False):
    return {"kind": kind, "what": short(what), "undo": short(undo) if undo else None, "risky": risky or kind == "risky"}

def option(words, *names):
    for i, w in enumerate(words[:-1]):
        if w.lower() in names: return words[i + 1]

def classify_words(words, raw, projects):
    name = re.split(r"[\\/]", words[0])[-1].lower()
    name = re.sub(r"\.(exe|cmd|bat)$", "", name)
    if words[0] != "pip" and any(words[i:i + 2] == ["-m", "pip"] for i in range(1, 4)):   # python, py or $py
        words = words[words.index("pip"):]; name = "pip"
    if name == "pip3": name = "pip"
    args = words[1:]; low = [w.lower() for w in args]
    first = next((w for w in low if not w.startswith("-")), "")

    if name in ("npm", "pnpm", "yarn", "cargo") and first == "publish" and "--dry-run" not in low: return [action("online", f"{name} publish")]
    if name in INSTALLERS:
        install, remove, undo, needs = INSTALLERS[name]
        if set(low) & (NO_EFFECT - {"--version"}) or low == ["--version"]: return []
        if needs and not set(needs) & set(low): return []
        if name == "pip" and {"-t", "--target", "--prefix"} & set(low): return []
        if install is None: kind, rest = ("installed" if name.startswith("install") else "removed"), args
        elif first in install or first in (remove or ()):
            kind = "installed" if first in install else "removed"
            rest = args[low.index(first) + 1:]
        else: return []
        names = [x for x in positional(rest) if x not in (".",)]
        if not names:
            return [action(kind, "pip packages from a requirements file")] if name == "pip" and kind == "installed" and {"-r", "--requirement"} & set(low) else []
        clean = [re.sub(r"(?<=.)(@|[=<>~!]=).*$", "", x) for x in names] if name in ("npm", "pnpm", "bun", "pip") else names
        # No undo advice when it would be wrong: unknown name, or pip removing itself.
        can_undo = kind == "installed" and undo and not re.search(r"[$%]|://", " ".join(clean)) and not (name == "pip" and {"pip", "setuptools", "wheel"} & set(clean))
        return [action(kind, f"{name}: {' '.join(names)}", f"{undo} {' '.join(clean)}" if can_undo else None)]
    if set(low) & {"--dry-run", "-whatif", "--help", "/?"}: return []
    if name == "uv" and low[:2] == ["tool", "install"] and positional(args[2:]):
        p = positional(args[2:])[0]; return [action("installed", f"uv tool: {p}", f"uv tool uninstall {p}")]
    if name == "dotnet" and low[:2] == ["tool", "install"] and {"-g", "--global"} & set(low) and positional(args[2:]):
        p = positional(args[2:])[0]; return [action("installed", f"dotnet tool: {p}", f"dotnet tool uninstall -g {p}")]
    if name in ("code", "cursor") and "--install-extension" in low:
        p = option(args, "--install-extension")
        return [action("installed", f"{name} extension: {p}", f"{name} --uninstall-extension {p}")] if p else []
    if name == "claude" and low[:2] in (["plugin", "install"], ["mcp", "add"]):
        p = (positional(args[2:]) or ["?"])[0]
        return [action("installed", f"claude {low[0]}: {p}", f"claude {low[0]} {'uninstall' if low[0] == 'plugin' else 'remove'} {p}")]
    if name == "msiexec" and args:
        for flag, kind in (("/i", "installed"), ("/package", "installed"), ("/x", "removed"), ("/uninstall", "removed")):
            if flag in low: return [action(kind, f"msi: {option(args, flag) or '?'}")]

    # Settings: names only, values can be secret.
    if name == "reg" and first in ("add", "delete", "import") and len(args) > 1:
        return [action("settings", f"registry {first}: {args[1]}" + (f" [{option(args, '/v')}]" if option(args, "/v") else ""))]
    if name in ("set-itemproperty", "new-itemproperty", "remove-itemproperty", "sp", "new-item", "remove-item", "ri"):
        path = option(args, "-path", "-literalpath") or (positional(args) or [""])[0]
        if re.match(r"(?i)^(registry::)?(hk|hkey_)\w+[:\\]", path):
            prop = option(args, "-name")
            verb = "delete" if name.startswith("remove") or name == "ri" else "set"
            return [action("settings", f"registry {verb}: {path}" + (f" [{prop}]" if prop else ""))]
    if name == "setx" and args: return [action("settings", f"environment variable: {next((w for w in args if not w.startswith('/')), '?')}")]
    if name.endswith("[environment]::setenvironmentvariable") or name.endswith("[system.environment]::setenvironmentvariable"):
        m = re.search(r"(?i)SetEnvironmentVariable\(\s*['\"]([\w()]+)['\"]", raw)
        return [action("settings", f"environment variable: {m[1] if m else '?'}")] if re.search(r"(?i)['\"]?(user|machine)\b['\"]?\s*\)", raw) else []
    if name == "git":
        i = 0
        while i < len(low) and low[i].startswith("-"): i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree") else 1
        sub, rest = (low[i] if i < len(low) else ""), low[i + 1:]
        if sub == "config" and {"--global", "--system"} & set(rest):
            words_left = [w for w in rest if not w.startswith("-") and w not in ("set", "unset")]
            changing = len(words_left) > 1 or any(w.startswith("--unset") or w == "unset" for w in rest)
            return [action("settings", f"git config: {words_left[0]}")] if words_left and changing and words_left[0] not in ("get", "list") else []
        if sub == "push" and "-n" not in rest:
            drop = bool({"--delete", "-d", "--prune"} & set(rest)) or any(re.match(r"^:.", w) for w in rest)
            force = drop or any(w in ("-f", "--force", "--mirror") or w.startswith("--force-with") for w in rest) or any(w.startswith("+") for w in rest)
            return [action("online", " ".join(["git push"] + args[i + 1:]), risky=force)]
        plain = args[i + 1:]
        letters = "".join(w[1:] for w in plain if re.match(r"^-[a-zA-Z]+$", w))                # -fd is -f -d
        if sub == "branch" and ("D" in letters or (("d" in letters or "--delete" in rest) and ("f" in letters or "--force" in rest))): return [action("risky", "git branch " + " ".join(plain))]
        if sub == "stash" and rest[:1] and rest[0] in ("drop", "clear"): return [action("risky", "git stash " + " ".join(plain))]
        if (sub == "checkout" and ({"--", "-f", "--force", "."} & set(rest))) or (sub == "restore" and rest and (not ("S" in letters or "--staged" in rest) or "W" in letters or "--worktree" in rest)): return [action("risky", f"git {sub} " + " ".join(plain))]
        if sub == "reset" and "--hard" in rest: return [action("risky", "git reset --hard " + " ".join(w for w in args[i + 1:] if w != "--hard"))]
        if sub == "clean" and any(re.match(r"^-\w*f", w) or w == "--force" for w in rest) and "n" not in letters: return [action("risky", "git clean " + " ".join(rest))]
        return []
    if name == "schtasks" and set(low) & {"/create", "/delete", "/change"}:
        return [action("settings", f"scheduled task {next(w for w in low if w in ('/create', '/delete', '/change'))[1:]}: {option(args, '/tn') or '?'}")]
    if name in ("register-scheduledtask", "unregister-scheduledtask", "new-service", "set-service", "remove-service", "new-netfirewallrule", "remove-netfirewallrule", "set-mppreference", "add-mppreference"):
        return [action("settings", f"{words[0]}: {option(args, '-taskname', '-name', '-displayname') or (positional(args) or ['?'])[0]}", risky="mppreference" in name)]
    if name == "set-executionpolicy" and "process" not in low: return [action("settings", " ".join(words), risky=True)]
    if name == "sc" and first in ("create", "config", "delete"): return [action("settings", f"service {first}: {args[1] if len(args) > 1 else '?'}")]
    if name == "netsh" and set(low) & {"add", "set", "delete"}: return [action("settings", "netsh " + " ".join(args[:4]))]
    if name == "crontab" and "-l" not in low: return [action("settings", "crontab edited")]
    if name == "systemctl" and first in ("enable", "disable", "mask"): return [action("settings", f"systemctl {first}: {' '.join(positional(args)[1:])}")]
    if name == "defaults" and first in ("write", "delete"): return [action("settings", f"macOS defaults {first}: {' '.join(args[1:3])}")]

    if name == "gh" and len(low) > 1 and (low[0], low[1]) in {("repo", "create"), ("repo", "delete"), ("repo", "edit"), ("release", "create"), ("release", "delete"), ("pr", "create"),
            ("pr", "merge"), ("pr", "comment"), ("issue", "create"), ("issue", "comment"), ("gist", "create"), ("secret", "set")}:
        return [action("online", "gh " + " ".join(args[:3] if low[1] != "set" else args[:2]), risky=low[1] == "delete")]
    if name == "twine" and first == "upload": return [action("online", "twine upload (PyPI)")]
    if name == "docker" and first == "push": return [action("online", " ".join(["docker"] + args))]

    if name == "find" and ("-delete" in low or any(low[i] in ("-exec", "-execdir", "-ok") and low[i + 1] == "rm" for i in range(len(low) - 1))):
        roots = []
        for w in args:
            if w.startswith("-") or w in ("(", "!"): break
            roots.append(w)
        return [action("deleted", f"{t} (files matched by find)", risky=norm(t) in ("/", HOME)) for t in roots if outside(norm(t), projects) or norm(t) in ("/", HOME)]
    if name in ("mv", "move", "move-item", "mi", "cp", "copy", "copy-item", "cpi"):
        places = [w for w in args if not w.startswith("-") and not re.match(r"^/[a-zA-Z]$", w)]
        if len(places) < 2: return []
        *sources, target = places; p = norm(target)
        moved = name.startswith("m") and any(outside(norm(x), projects) for x in sources)
        if not moved and not outside(p, projects): return []
        return [action("files", f"{'moved' if name.startswith('m') else 'copied'}: {', '.join(sources[:3])} -> {target}", risky=bool(IMPORTANT.search(p) or IMPORTANT.search(p + "/")))]
    if name in ("rm", "remove-item", "ri", "del", "erase", "rmdir", "rd", "shred", "unlink"):
        unix = name in ("rm", "remove-item", "ri", "shred", "unlink")
        targets = [w for w in args if not w.startswith("-") and (unix or not re.match(r"^/[a-zA-Z]$", w))]
        out = []
        if name != "rm": targets = [t for w in targets for t in w.split(",") if t]     # PowerShell lists
        for t in targets:
            p = norm(t)
            wipe = re.sub(r"/\*$", "", p) in ("", "/", HOME) and (t.startswith(("/", "~", "$HOME")) or is_absolute(p))
            if wipe or outside(p, projects): out.append(action("deleted", t, risky=wipe))
        return out
    return []

def classify_command(text, shell, projects, depth=0):
    found, previous, variables = [], "", {}
    def expand(word): return re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda m: variables.get(m[1] or m[2], m[0]), word)
    powershell = shell == "PowerShell"
    bare = re.sub(r"'[^']*'|\"[^\"]*\"", "''", drop_heredocs(text))
    m = re.search(r"(?:^|[\s;|&])(?:bash|sh|zsh|source|\.)\s+<\(\s*(?:curl|wget)\b[^)]*?(https?://[^\s)]+)?[^)]*\)", bare)
    if m: found.append(action("risky", f"ran a script straight from the internet: {m[1] or '?'}"))
    for words, redirects, piped in split_commands(text, powershell):
        for w in words:                         # NAME=value before a command, or on its own line
            m = re.match(r"^(\w+)=(.*)$", w, re.S)
            if not m: break
            variables.pop(m[1], None)
            if "$" not in m[2] and "`" not in m[2]: variables[m[1]] = m[2]
        words, redirects = [expand(w) for w in words], [expand(w) for w in redirects]
        for target in redirects:
            p = norm(target)
            if outside(p, projects): found.append(action("files", target, risky=bool(IMPORTANT.search(p))))
        words = unwrap(words)
        if not words: continue
        name = re.sub(r"\.(exe|cmd)$", "", re.split(r"[\\/]", words[0])[-1].lower())
        low = [w.lower() for w in words]
        downloads = ("curl", "wget", "irm", "iwr", "invoke-restmethod", "invoke-webrequest")
        if (piped and previous in downloads and (name in ("iex", "invoke-expression") or name in ("sh", "bash", "zsh") and "-c" not in low)) \
                or (previous in ("iex", "invoke-expression") and name in downloads):
            url = re.search(r"https?://[^\s'\"|)]+", text)
            found.append(action("risky", f"ran a script straight from the internet: {url[0] if url else '?'}"))
        previous = name
        inner = next((i for i, w in enumerate(low) if i and (w in ("-command", "-c", "-lc", "/c"))), None)
        if name in ("powershell", "pwsh", "bash", "sh", "zsh", "cmd") and inner and depth < 2:
            nested = "PowerShell" if name in ("powershell", "pwsh") else "Bash"
            found += classify_command(" ".join(words[inner + 1:]), nested, projects, depth + 1)
            continue
        if name == "tee":
            for t in positional(words[1:]):
                if outside(norm(t), projects): found.append(action("files", t, risky=bool(IMPORTANT.search(norm(t)))))
            continue
        found += classify_words(words, text, projects)
    return found

# ---------- history ----------
NOT_RUN = re.compile(r"The user doesn't want to|Permission (for|to) |The server-side auto mode classifier|<tool_use_error>|PreToolUse:"
                     r"|This is not a judgement against|.{0,300} is blocked\. This path is protected", re.S)

def outcome(block, row):
    """ok, failed (it ran, maybe partly) or not run (refused by the person, or stopped by a safety check)."""
    if not block.get("is_error"): return "ok"
    decision = row.get("permissionDecision")
    if isinstance(decision, dict) and decision.get("decision") == "reject": return "not run"
    text = block.get("content")
    if isinstance(text, list): text = " ".join(str(x.get("text", "")) for x in text if isinstance(x, dict))
    return "not run" if NOT_RUN.match(str(text or "").lstrip()) else "failed"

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
    uses, results, cwds, bad, first = [], {}, [], 0, None
    try: handle = open(path, encoding="utf-8", errors="replace")
    except OSError: return path, [], {}, 1, None
    with handle:
        for line in handle:
            # Cheap text test first: most of the history is conversation, not tool calls.
            if '"tool_use"' not in line and '"tool_result"' not in line: continue
            try: row = sound(json.loads(line))
            except (ValueError, RecursionError): bad += 1; continue
            blocks = row["message"]["content"] if row else None
            if not isinstance(blocks, list): continue
            cwd = row.get("cwd")
            if isinstance(cwd, str) and norm(cwd) not in cwds: cwds.append(norm(cwd))
            when = str(row.get("timestamp") or "")
            if when and (first is None or when < first): first = when
            for b in blocks:
                if not isinstance(b, dict): continue
                if b.get("type") == "tool_result": results[b.get("tool_use_id")] = outcome(b, row)
                elif b.get("type") == "tool_use" and isinstance(b.get("input"), dict) and (b.get("name") in SHELLS or b.get("name") in WRITERS) and when >= since:
                    uses.append((b.get("id"), b["name"], b["input"], when, cwd or "", str(row.get("sessionId") or "")))
    found = []
    for i, name, data, when, cwd, session in uses:
        if name in SHELLS:
            command = data.get("command")
            acts = classify_command(command, name, cwds) if isinstance(command, str) else []
            if data.get("dangerouslyDisableSandbox"): acts.append(action("risky", f"ran outside the sandbox: {command}"))
        else:
            target = str(data.get(WRITERS[name]) or ""); p = norm(target)
            acts = [action("files", target, risky=bool(IMPORTANT.search(p)))] if outside(p, cwds) else []
        for n, act in enumerate(acts):
            found.append(((i, n), dict(act, tool=name, when=when, project=short(cwd, 400), session=session)))
    return path, found, results, bad, first

def parse_since(text):
    try: return datetime.strptime(text, "%Y-%m-%d").astimezone()
    except ValueError: raise ValueError(f"Use YYYY-MM-DD, not '{text}'.") from None

def local(when):
    try: return datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError: return "?"

def report(history, since, workers=1):
    since_text = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    files = [p for p in Path(history).rglob("*.jsonl") if p.stat().st_mtime >= since.timestamp()]
    files.sort(key=lambda p: -p.stat().st_size)
    jobs = [(str(p), since_text) for p in files]
    if workers > 1 and sum(p.stat().st_size for p in files) > 30_000_000:
        with ProcessPoolExecutor(workers) as pool: parts = list(pool.map(read_file, jobs, chunksize=4))
    else: parts = [read_file(j) for j in jobs]
    calls, results, bad, first = {}, {}, 0, None
    for _, found, res, errors, start in parts:
        for key, act in found: calls.setdefault(key, act)       # resumed sessions repeat old lines
        results.update(res); bad += errors
        if start and (first is None or start < first): first = start
    groups = {}
    for (call, _), act in calls.items():
        status = results.get(call, "unknown")
        # A file edit that reports an error wrote nothing.
        if status == "failed" and act["tool"] not in SHELLS: status = "not run"
        same = norm(act["what"]) if act["kind"] in ("files", "deleted") else act["what"].lower() + (act["project"] if act["kind"] == "online" else "")
        g = groups.setdefault((act["kind"], same, status == "not run"), dict(act, count=0, first=act["when"], last=act["when"], statuses=set(), projects=set()))
        g["count"] += 1; g["statuses"].add(status); g["projects"].add(act["project"]); g["risky"] |= act["risky"]
        g["first"], g["last"] = min(g["first"], act["when"]), max(g["last"], act["when"])
    actions = []
    for g in groups.values():
        status = next(s for s in ("ok", "unknown", "failed", "not run") if s in g["statuses"])
        actions.append({"kind": g["kind"], "what": g["what"], "risky": g["risky"], "status": status, "count": g["count"],
                        "first": local(g["first"]), "last": local(g["last"]), "projects": sorted(g["projects"]), "undo": g["undo"]})
    actions.sort(key=lambda x: x["last"], reverse=True)
    actions.sort(key=lambda x: (x["status"] == "not run", list(KINDS).index(x["kind"]), not x["risky"]))
    return {"since": since.strftime("%Y-%m-%d"), "history_starts": local(first) if first else None, "files_read": len(files), "unreadable_lines": bad, "actions": actions}

def folder_summary(rows):
    """Many ordinary files become one line per folder; important ones stay visible."""
    keep, folders = [x for x in rows if x["risky"]], {}
    for x in rows:
        if x["risky"]: continue
        p = norm(x["what"]); parts = p.split("/")
        depth = len(HOME.split("/")) + 2 if inside(p, HOME) else 2
        folder = "/".join(parts[:min(depth, len(parts) - 1)]) + "/"
        g = folders.setdefault(folder, dict(x, what=folder, files=0, count=1, status="ok"))
        g["files"] += 1; g["last"] = max(g["last"], x["last"])
    for g in folders.values(): g["what"] += f"  ({g['files']} file{'s' if g['files'] > 1 else ''})"
    return keep + sorted(folders.values(), key=lambda g: g["last"], reverse=True)

def main():
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--days", type=lambda n: max(0, min(int(n), 3650)), default=7, help="how far back to look (default 7)")
    cli.add_argument("--since", help="start date, YYYY-MM-DD")
    cli.add_argument("--kind", choices=list(KINDS), help="show one section in full")
    cli.add_argument("--limit", type=lambda n: max(0, min(int(n), 3650)), default=15, help="lines per section (default 15)")
    cli.add_argument("--json", action="store_true")
    cli.add_argument("--history", type=Path, default=base / "projects", help="history folder")
    o = cli.parse_args()
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try: since = parse_since(o.since) if o.since else datetime.now().astimezone() - timedelta(days=o.days)
    except ValueError as e: cli.error(str(e))
    if not o.history.is_dir(): sys.exit(f"No Claude Code history found in {o.history}")
    r = report(o.history, since, workers=min(4, max(1, (os.cpu_count() or 2) // 2)))
    if o.kind: r["actions"] = [x for x in r["actions"] if x["kind"] == o.kind]
    if o.json: print(json.dumps(r, indent=1, ensure_ascii=False)); return
    print(f"AGENT-DID-WHAT  since {r['since']}   (read-only, {r['files_read']} history files)")
    stopped = [x for x in r["actions"] if x["status"] == "not run"]
    r["actions"] = [x for x in r["actions"] if x["status"] != "not run"]
    if not r["actions"]: print("\nNothing found outside the projects.")
    for kind, title in KINDS.items():
        rows = [x for x in r["actions"] if x["kind"] == kind]
        if not rows: continue
        print(f"\n{title} ({len(rows)})")
        if kind == "files" and not o.kind: rows = folder_summary(rows)
        for x in rows[:None if o.kind else o.limit]:
            note = {"failed": "  [FAILED, may be partly done]", "unknown": "  [result unknown]"}.get(x["status"], "")
            where = "  in " + re.split(r"[\\/]", x["projects"][0].rstrip("\\/"))[-1] if kind in ("online", "risky") and x["projects"][0] else ""
            print(f"  {'!' if x['risky'] else ' '} {x['last']}  {x['what']}{'  x' + str(x['count']) if x['count'] > 1 else ''}{where}{note}")
            if x["undo"] and x["status"] != "failed": print(f"        undo: {x['undo']}")
        if not o.kind and len(rows) > o.limit: print(f"    ... {len(rows) - o.limit} more: --kind {kind}")
    if stopped:
        print(f"\nNOT RUN: refused by you, or blocked ({len(stopped)})")
        for x in stopped[:None if o.kind else 5]: print(f"    {x['last']}  [{x['kind']}] {x['what']}")
        if not o.kind and len(stopped) > 5: print(f"    ... {len(stopped) - 5} more: use --kind or --json")
    print("\nLIMITS")
    if r["history_starts"]: print(f"  Oldest action read: {r['history_starts']}. Claude Code deletes old history.")
    if r["unreadable_lines"]: print(f"  {r['unreadable_lines']} unreadable lines skipped.")
    print("  Shows commands the agent ran, not what those programs or scripts did next.")

if __name__ == "__main__": main()
