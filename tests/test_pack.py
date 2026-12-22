"""The pack itself: every skill is complete, and no script can write, except bring-back's --save."""
import importlib.util, json, re, time, unittest
from pathlib import Path
ROOT = Path(__file__).parents[1]
SKILLS = sorted(p for p in (ROOT / "skills").iterdir() if p.is_dir())

class Pack(unittest.TestCase):
    def test_six_skills(self): self.assertEqual([p.name for p in SKILLS], ["blame", "bring-back", "loose-ends", "receipt", "rules", "safe-to-publish"])
    def test_each_skill_is_complete(self):
        for p in SKILLS:
            with self.subTest(p.name):
                text = (p / "SKILL.md").read_text(encoding="utf-8"); head = text.split("---")[1]
                self.assertEqual(re.search(r"^name: (.+)$", head, re.M)[1], p.name)
                self.assertLess(len(re.search(r"^description: (.+)$", head, re.M)[1]), 1024)
                self.assertTrue(any(f.name in text for f in (p / "scripts").iterdir()))
    def test_readmes_list_every_command(self):
        for name in ("README.md", "README.fr.md"):
            for p in SKILLS: self.assertIn(f"/aftercare:{p.name}`", (ROOT / name).read_text(encoding="utf-8"))
    def test_no_network_and_no_writing(self):
        for f in (ROOT / "skills").rglob("*.py"):
            text = f.read_text(encoding="utf-8")
            with self.subTest(f.name):
                self.assertNotRegex(text, r"(?m)^\s*(import|from) .*\b(socket|urllib|http|requests|shutil)\b")
                self.assertNotRegex(text, r"write_(text|bytes)\(|\.unlink\(|os\.(remove|rename|replace)\(")
                self.assertEqual(len(re.findall(r'open\([^)]*, "[wax]b?"', text)), 1 if f.name == "bring_back.py" else 0)
    def test_masking_is_quick_and_works(self):
        for f in (ROOT / "skills").rglob("*.py"):
            spec = importlib.util.spec_from_file_location(f.stem, f); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
            hide = next((getattr(m, n) for n in ("mask", "clean", "short") if hasattr(m, n)), None)
            if f.name == "safe_to_publish.py": continue
            call = lambda t: hide(t, 200) if f.name == "stop_asking_me.py" else hide(t)
            with self.subTest(f.name):
                self.assertNotIn("Zq8Xw7", call("run MY_API_KEY=Zq8Xw7 --db_password_old: Zq8Xw7"))
                for t in ("a" * 61 + "_TOKEN=Zq8Xw7", 'password = "correct Zq8Xw7 battery"', "mot de passe : Zq8Xw7", "mon mot de passe est Zq8Xw7", "DB_PASS=Zq8Xw7", "Authorization: Bearer Zq8Xw7Zq8Xw7", "-----BEGIN PRIVATE " + "KEY-----\nZq8Xw7", '{\\"password\\": \\"Zq8Xw7\\"}', "--token Zq8Xw7"):
                    self.assertNotIn("Zq8Xw7", call(t), t)
                for t in () if f.name == "agent_did_what.py" else ("Le token est valide.", "compass=north", "the password field is empty"): self.assertEqual(call(t), t)
                start = time.time(); call("aB3-" * 50_000); call("secret" * 30_000); call("://" * 30_000); self.assertLess(time.time() - start, 2)
    def test_manifests(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8")); market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])

if __name__ == "__main__": unittest.main()
