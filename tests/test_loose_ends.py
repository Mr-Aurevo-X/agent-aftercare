import json, subprocess, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
SCRIPT = Path(__file__).parents[1] / "skills/loose-ends/scripts/loose_ends.py"
sys.path.insert(0, str(SCRIPT.parent))
import loose_ends as l
NOW = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()

def say(text, **k): return {"type": "user", "timestamp": NOW, "cwd": k.pop("cwd", "/gone"), "message": {"content": text}, **k}
def agent(text=None, tool=None, data=None): return {"type": "assistant", "timestamp": NOW, "message": {"content": [{"type": "text", "text": text} if text else {"type": "tool_use", "name": tool, "input": data}]}}
def plan(*status): return agent(tool="mcp__ccd_turn__update_plan", data={"items": [{"content": f"s{n}", "status": x} for n, x in enumerate(status, 1)]})
def tick(**k): return agent(tool="mcp__ccd_turn__update_plan", data=k)

class LooseEnds(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(t.cleanup); self.d = Path(t.name); (self.d / "projects/p").mkdir(parents=True)
    def run_(self, *sessions, git=False):
        for n, rows in enumerate(sessions): (self.d / f"projects/p/s{n}.jsonl").write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows), encoding="utf-8")
        return l.report(self.d, 14, with_git=git)
    def one(self, *rows): return self.run_(rows)["sessions"][0]

    def test_question(self):
        self.assertEqual(self.one(say("go"), plan("completed"), agent("Fait.\n\n**Je publie ?**"))["ask"], "Je publie ?")
        self.assertIsNone(self.one(say("salut"), agent("Que veux-tu faire ?"))["ask"])
        self.assertIsNone(self.one(say("go"), agent("Je publie ?"), say("oui"), agent("Fait."))["ask"])
        self.assertIsNone(self.one(say("go"), agent("Pourquoi ? Parce que."))["ask"])
    def test_no_answer(self):
        self.assertEqual(self.one(say("go"), agent("ok"), say("et la suite"))["waiting"], "et la suite")
        self.assertIsNone(self.one(say("go"), agent("ok"))["waiting"])
    def test_app_messages_are_not_the_person(self):
        s = self.one(say("go"), plan("completed"), agent("On continue ?"), say("<task-notification>x"), say("meta", isMeta=True), say([{"type": "tool_result", "content": "x"}])); self.assertEqual((s["ask"], s["turns"]), ("On continue ?", 1))
    def test_plan(self):
        self.assertEqual(self.one(say("go"), plan("in_progress", "pending", "pending"), tick(advance=True))["steps"], ["s2", "s3"])
        self.assertEqual(self.one(say("go"), plan("in_progress", "pending"), tick(advance=True))["steps"], [])
        self.assertEqual(self.one(say("go"), plan("in_progress", "pending", "pending"), tick(done=[1, 2], start=3))["steps"], [])
        self.assertEqual(self.one(say("go"), agent(tool="TaskCreate", data={"subject": "a"}), agent(tool="TaskCreate", data={"subject": "b"}), agent(tool="TaskUpdate", data={"taskId": "1", "status": "completed"}))["steps"], ["b"])
    def test_left_over_words(self):
        for text in ("Il reste à tester sur Mac.", "Je n'ai pas testé Linux.", "The Mac build is untested.", "I have not run the slow tests.", "Rien n'est encore publié, c'est en attente."):
            with self.subTest(text): self.assertEqual(len(self.one(say("go"), agent(text))["left"]), 1)
        for text in ("Tout est fait.", "Le reste est propre.", "```\nTODO x\n```", "All tests pass.", "Il ne reste aucune modification en attente.", "Rien en attente.", "There are no remaining failures.", "Il reste de la marge.", "Il reste uniquement sur ton PC.", "Pourquoi ce n'est pas encore construit"):
            with self.subTest(text): self.assertEqual(self.one(say("go"), agent(text))["left"], [])
    def test_heading_brings_its_list(self): self.assertIn("tester Mac", self.one(say("go"), agent("Il reste deux points :\n- tester Mac\n- publier"))["left"][0][1])
    def test_running_session_is_left_out(self):
        row = say("go"); row["timestamp"] = datetime.now(timezone.utc).isoformat(); self.assertTrue(self.one(row)["active"]); self.assertFalse(self.one(say("go"))["active"])
    def test_command_is_not_a_waiting_message(self): self.assertIsNone(self.one(say("go"), agent("ok"), say("<command-name>/x</command-name>"))["waiting"])
    def test_only_final_words_of_a_turn_count(self): self.assertEqual(self.one(say("go"), agent("Il reste à tester."), agent("Tout est testé."))["left"], [])
    def test_forks_once_and_bad_lines(self):
        rows = [say("go"), plan("completed"), "{bad", "[]", agent("Je publie ?")]; self.assertEqual(len(self.run_(rows, rows)["sessions"]), 1)
    def test_secrets(self): self.assertNotIn("hunter2", json.dumps(self.one(say("password=hunter2"))))
    def test_git(self):
        repo = self.d / "r"; repo.mkdir(); subprocess.run(["git", "init", "-q", str(repo)], check=True); (repo / "a").write_text("x")
        self.assertEqual(self.run_([say("go", cwd=str(repo)), agent("ok")], git=True)["repos"][0]["uncommitted"], 1)
    def test_branch_never_pushed(self):
        line = l.git_line(dict(path="/r", uncommitted=0, files=[], unsent=2, tracked=False, stashes=0, last_commit="2026-01-01"), [dict(id="abcdefghij", folders=["/r/sub"]), dict(id="zz", folders=["/r2"])])
        self.assertIn("only here", line); self.assertIn("abcdefgh", line); self.assertNotIn("zz", line)
    def test_cli(self):
        self.run_([say("go"), plan("completed"), agent("Je publie ?")]); r = subprocess.run([sys.executable, "-B", str(SCRIPT), "--base", str(self.d)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("Je publie ?", r.stdout)

if __name__ == "__main__": unittest.main()
