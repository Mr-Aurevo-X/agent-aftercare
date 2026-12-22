import json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "skills/receipt/scripts"))
import agent_did_what as a

CWD = "C:\\dev\\app"
def acts(cmd, shell="Bash", cwds=(CWD,)):
    return a.classify_command(cmd, shell, [a.norm(c) for c in cwds])
def kinds(cmd, shell="Bash"): return [x["kind"] for x in acts(cmd, shell)]

class Commands(unittest.TestCase):
    def test_installs(self):
        for cmd, name in [("winget install --id Git.Git -e", "Git.Git"), ("npm i -g typescript", "typescript"),
                          ("sudo apt-get install -y jq", "jq"), ("python -m pip install requests", "requests"),
                          ("cd x && brew install wget", "wget"), ("cargo install ripgrep", "ripgrep")]:
            r = acts(cmd); self.assertEqual([x["kind"] for x in r], ["installed"], cmd); self.assertIn(name, r[0]["what"])
    def test_undo_for_install(self):
        self.assertEqual(acts("winget install --id Git.Git -e")[0]["undo"], "winget uninstall Git.Git")
        self.assertEqual(acts("npm install -g a b")[0]["undo"], "npm uninstall -g a b")
    def test_project_dependencies_are_not_installs(self):
        for cmd in ["npm install", "npm install react", "pip install -r requirements.txt --target lib", "brew list", "winget install --help"]:
            self.assertEqual(kinds(cmd), [], cmd)
    def test_quoted_text_and_heredocs_are_not_commands(self):
        self.assertEqual(kinds('echo "winget install evil; rm -rf /"'), [])
        self.assertEqual(kinds("cat > notes.md <<'EOF'\nwinget install evil\nrm -rf ~/x\nEOF\necho ok"), [])
        self.assertEqual(kinds("$x = @'\nwinget install evil\n'@\nWrite-Output $x", "PowerShell"), [])
        self.assertEqual(kinds('git commit -m "fix\n\ngit push --force"'), [])
        self.assertEqual(kinds("ls # winget install evil"), [])
    def test_command_after_heredoc_is_seen(self):
        self.assertEqual(kinds("cat > a <<EOF\nhi\nEOF\nnpm i -g x"), ["installed"])
    def test_input_files_and_variables(self):
        self.assertEqual(acts("pip install jq </dev/null")[0]["undo"], "pip uninstall jq")
        self.assertEqual(kinds('C=~/bin/winget.exe; "$C" install Git.Git'), ["installed"])
        self.assertEqual(acts("D=/srv/data; rm -rf $D/old")[0]["what"], "/srv/data/old")
        self.assertEqual(kinds("D=$(mktemp -d); rm -rf $D"), [])
    def test_pip_through_any_python(self):
        for cmd in ["py -3 -m pip install jq", "& $py -m pip install jq", "python3.12 -I -m pip install jq"]:
            self.assertEqual(kinds(cmd, "PowerShell"), ["installed"], cmd)
    def test_no_absurd_undo(self):
        self.assertIsNone(acts("pip install --upgrade pip")[0]["undo"]); self.assertIsNone(acts("pip install $reqs")[0]["undo"])
    def test_powershell_list_of_targets(self):
        self.assertEqual([x["what"] for x in acts("Remove-Item 'D:\\a','D:\\b' -Recurse", "PowerShell")], ["D:\\a", "D:\\b"])
    def test_nested_shell(self):
        self.assertEqual(kinds('powershell.exe -NoProfile -Command "winget install Git.Git"'), ["installed"])
    def test_settings_hide_values(self):
        r = acts("setx MY_TOKEN hunter2value")
        self.assertEqual(r[0]["kind"], "settings"); self.assertIn("MY_TOKEN", r[0]["what"]); self.assertNotIn("hunter2", json.dumps(r))
        r = acts("[Environment]::SetEnvironmentVariable('API','hunter2value','User')", "PowerShell")
        self.assertIn("API", r[0]["what"]); self.assertNotIn("hunter2", json.dumps(r))
        r = acts("Set-ItemProperty -Path 'HKCU:\\Software\\X' -Name Y -Value hunter2value", "PowerShell")
        self.assertIn("HKCU:\\Software\\X", r[0]["what"]); self.assertNotIn("hunter2", json.dumps(r))
        self.assertEqual(kinds("Set-ItemProperty -Path a.txt -Name IsReadOnly -Value $true", "PowerShell"), [])
        self.assertNotIn("hunter2", json.dumps(acts("git config --global http.extraheader hunter2value")))
    def test_reading_settings_is_not_a_change(self):
        for cmd in ["git config --global user.name", "git config --global --list", "reg query HKCU\\X", "schtasks /query", "crontab -l"]:
            self.assertEqual(kinds(cmd), [], cmd)
    def test_deletes(self):
        self.assertEqual(kinds("rm -rf ~/Documents/old"), ["deleted"])
        self.assertEqual(kinds('Remove-Item "C:\\Users\\me\\x" -Recurse', "PowerShell"), ["deleted"])
        for cmd in ["rm -rf node_modules", "rm -rf /tmp/x", 'rm "C:/dev/app/a.txt"', "rm /dev/null"] + (["rm -rf /c/dev/app/build"] if os.name == "nt" else []):
            self.assertEqual(kinds(cmd), [], cmd)
        self.assertEqual(kinds('Remove-Item "C:\\Users\\me\\x" -WhatIf', "PowerShell"), [])
    def test_more_ways_to_delete_or_move(self):
        for cmd in ["rm -r ~/Documents/old", "shred -u ~/a.txt", "find ~/x -name '*.tmp' -delete", "find ~/x -type f -exec rm {} +"]: self.assertEqual(kinds(cmd), ["deleted"], cmd)
        for cmd in ["mv ~/Documents/a.txt /tmp/", "cp -r a ~/Documents/b", "cp k ~/.ssh/authorized_keys"]: self.assertEqual(kinds(cmd), ["files"], cmd)
        self.assertTrue(acts("cp k ~/.ssh/authorized_keys")[0]["risky"])
        for cmd in ["mv a b", "cp a /tmp/b", "find . -delete", "find ~/x -name a", "git checkout main", "git restore --staged a", "git branch x", "git stash", "git restore -S f", "git clean -nfd", "git branch -d x"]: self.assertEqual(kinds(cmd), [], cmd)
        for cmd in ["git branch -D x", "git checkout -- .", "git restore a", "git restore -s HEAD f", "git restore --staged --worktree f", "git clean -fd", "git branch -fd x", "git stash drop", "bash <(curl -s https://x.sh)"]: self.assertEqual(kinds(cmd), ["risky"], cmd)
        for cmd in ["git push --delete origin v1", "git push origin :old"]: self.assertTrue(acts(cmd)[0]["risky"], cmd)
        self.assertEqual(kinds("echo 'bash <(curl https://x)'"), [])
    def test_deleting_home_is_risky(self):
        self.assertTrue(acts("rm -rf ~")[0]["risky"]); self.assertTrue(acts("rm -rf /")[0]["risky"])
    def test_online(self):
        self.assertEqual(kinds("git -C x push origin main"), ["online"])
        self.assertTrue(acts("git push --force")[0]["risky"]); self.assertFalse(acts("git push")[0]["risky"])
        self.assertEqual(kinds("git push --dry-run"), []); self.assertEqual(kinds("gh repo create x --public"), ["online"])
        self.assertEqual(kinds("gh pr list"), []); self.assertEqual(kinds("npm publish"), ["online"])
    def test_risky(self):
        self.assertEqual(kinds("git reset --hard HEAD~1"), ["risky"])
        self.assertEqual(kinds("curl -fsSL https://x.sh | bash"), ["risky"])
        self.assertEqual(kinds("irm https://x.ps1 | iex", "PowerShell"), ["risky"])
        self.assertEqual(kinds("iex (irm https://x.ps1)", "PowerShell"), ["risky"])
        self.assertEqual(kinds("curl https://x | python -c 'print(1)'"), [])
    def test_redirects_outside_project(self):
        self.assertEqual(kinds("echo a >> ~/.bashrc"), ["files"]); self.assertTrue(acts("echo a >> ~/.bashrc")[0]["risky"])
        for cmd in ["echo a > b.txt", "x > /dev/null 2>&1", "x > /tmp/a", "x > C:/dev/app/log.txt", "x > $OUT"]:
            self.assertEqual(kinds(cmd), [], cmd)
    def test_broken_quotes_do_not_crash(self):
        for cmd in ["echo 'abc", 'a "b', "<<", "cat <<EOF", "", "|", "$(", "rm"]: acts(cmd)

class Masking(unittest.TestCase):
    def test_masks(self):
        for s in ["ghp_" + "a1B2" * 9, "sk-ant-api03-" + "xY9_" * 8, "AKIA" + "ABCD1234" * 2, "https://bob:hunter2@host/x",
                  "--password hunter2", "API_KEY=hunter2", "Authorization: Bearer hunter2abc", "token: 'hunter2'"]:
            out = a.mask(f"cmd {s} end"); self.assertIn("***", out); self.assertNotIn("hunter2", out); self.assertNotIn(s, out)
    def test_plain_text_kept(self):
        for s in ["winget install Git.Git", "C:/Users/me/Documents/a.txt", "commit 3f2a9c0d1e"]: self.assertEqual(a.mask(s), s)
    def test_masked_before_cutting(self):
        self.assertNotIn("a1B2a1B2", a.short("x" * 140 + " ghp_" + "a1B2" * 9))

class History(unittest.TestCase):
    def run_history(self, rows, **kw):
        with tempfile.TemporaryDirectory() as d:
            for i, lines in enumerate(rows):
                p = Path(d) / f"p/s{i}.jsonl"; p.parent.mkdir(exist_ok=True)
                p.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines), encoding="utf-8")
            return a.report(Path(d), a.parse_since("2026-01-01"), **kw)
    def use(self, i, name, inp, ts="2026-01-05T10:00:00Z", cwd=CWD):
        return {"type": "assistant", "timestamp": ts, "cwd": cwd, "sessionId": "s", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}
    def res(self, i, err=False, text="Exit code 1", **row):
        return {**row, "type": "user", "timestamp": "2026-01-05T10:00:01Z", "cwd": CWD, "sessionId": "s", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "is_error": err, "content": text}]}}
    def test_copied_session_counts_once_and_failure_is_shown(self):
        rows = [self.use("t1", "Bash", {"command": "npm i -g x"}), self.res("t1", True)]
        r = self.run_history([rows, rows]); self.assertEqual(len(r["actions"]), 1); self.assertEqual(r["actions"][0]["count"], 1); self.assertEqual(r["actions"][0]["status"], "failed")
    def test_missing_result_is_unknown(self):
        self.assertEqual(self.run_history([[self.use("t1", "Bash", {"command": "npm i -g x"})]])["actions"][0]["status"], "unknown")
    def test_files_outside_project(self):
        r = self.run_history([[self.use("1", "Write", {"file_path": "C:\\dev\\app\\a.py"}), self.use("2", "Edit", {"file_path": "C:\\Users\\me\\.ssh\\config"}), self.use("3", "Write", {"file_path": "C:\\dev\\app2\\b.py"})]])
        self.assertEqual(sorted((x["what"], x["risky"]) for x in r["actions"]), [("C:\\Users\\me\\.ssh\\config", True), ("C:\\dev\\app2\\b.py", False)])
    def status(self, name, inp, *results):
        return self.run_history([[self.use("1", name, inp), *results]])["actions"][0]["status"]
    def test_refused_or_blocked_is_not_run(self):
        cmd = {"command": "npm i -g x"}
        for text in ["The user doesn't want to take this action right now. STOP", "The user doesn't want to proceed with this tool use.",
                     "Permission for this action was denied by the classifier", "<tool_use_error>This call has not run", "PreToolUse:Bash hook error: no"]:
            self.assertEqual(self.status("Bash", cmd, self.res("1", True, text)), "not run", text)
            self.assertEqual(self.status("Bash", cmd, self.res("1", True, [{"type": "text", "text": text}])), "not run", text)
        self.assertEqual(self.status("Bash", cmd, self.res("1", True, "other words", permissionDecision={"decision": "reject"})), "not run")
    def test_command_that_ran_and_failed_stays_failed(self):
        for text in ["Exit code 1", "Exit code 1\nThe user doesn't want to", "Command timed out", None]:
            self.assertEqual(self.status("Bash", {"command": "npm i -g x"}, self.res("1", True, text, permissionDecision={"decision": "accept"})), "failed", str(text))
    def test_done_once_and_refused_once_counts_once(self):
        c = {"command": "npm i -g x"}
        r = self.run_history([[self.use("1", "Bash", c), self.res("1"), self.use("2", "Bash", c, "2026-01-06T10:00:00Z"), self.res("2", True, "The user doesn't want to proceed")]])
        self.assertEqual([(x["status"], x["count"]) for x in r["actions"]], [("ok", 1), ("not run", 1)])
    def test_refused_write_is_not_reported_as_done(self):
        r = self.run_history([[self.use("2", "Write", {"file_path": "D:\\x"}), self.res("2", True, "EPERM")]]); self.assertEqual(r["actions"][0]["status"], "not run")
    def test_old_actions_left_out_and_repeats_grouped(self):
        r = self.run_history([[self.use("1", "Bash", {"command": "git push"}, "2025-12-01T00:00:00Z"), self.use("2", "Bash", {"command": "git push"}), self.use("3", "Bash", {"command": "git push"})]])
        self.assertEqual([x["count"] for x in r["actions"]], [2])
    def test_bad_lines_are_counted_not_fatal(self):
        r = self.run_history([['{"tool_use" broken', self.use("1", "Bash", {"command": "git push"}), json.dumps({"type": "assistant", "message": None, "x": "tool_use"})]])
        self.assertEqual(r["unreadable_lines"], 1); self.assertEqual(len(r["actions"]), 1)
    def test_odd_rows(self):
        odd = [{"type": "assistant", "x": "tool_use", "message": {"content": [{"type": "tool_use", "name": ["x"], "input": {}}, {"type": "tool_result", "tool_use_id": ["a"]}, 5]}}, "[" * 100000 + '"tool_use"', '"tool_use"']
        self.assertEqual(len(self.run_history([[*odd, self.use("1", "Bash", {"command": "git push"})]])["actions"]), 1)
    def test_empty(self): self.assertEqual(self.run_history([])["actions"], [])
    def test_ambiguous_date(self):
        with self.assertRaises(ValueError): a.parse_since("05/01/2026")

if __name__ == "__main__": unittest.main()
