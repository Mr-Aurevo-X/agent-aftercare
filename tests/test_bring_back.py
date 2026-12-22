import json, os, subprocess, sys, tempfile, unittest
from datetime import datetime
from pathlib import Path
SCRIPT = Path(__file__).parents[1] / "skills/bring-back/scripts/bring_back.py"
sys.path.insert(0, str(SCRIPT.parent))
import bring_back as b

class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name)
        self.work = self.d / "work"; self.work.mkdir(); (self.d / "projects/p").mkdir(parents=True); (self.d / "file-history/s1").mkdir(parents=True)
        self.rows = []
    def edit(self, name, before, after=None, ts="2026-01-05T10:00:00Z"):
        self.rows.append({"type": "user", "timestamp": ts, "message": {}, "toolUseResult": {"filePath": str(self.work / name), "originalFile": before, "content": after}})
    def copy(self, name, data, ts, wrap="snapshot"):
        n = f"{len(self.rows)}@v1"; (self.d / "file-history/s1" / n).write_bytes(data)
        entry = {"backupFileName": n, "backupTime": ts, "realParentDir": str(self.work)}
        self.rows.append({"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {name: entry}}} if wrap == "snapshot" else {"type": "file-history-delta", "trackingPath": name, "backup": entry})
    def found(self):
        (self.d / "projects/p/s1.jsonl").write_text("\n".join(json.dumps(r) for r in self.rows), encoding="utf-8")
        return b.collect(self.d, datetime(2020, 1, 1))
    def cli(self, *args):
        self.found()
        return subprocess.run([sys.executable, "-B", str(SCRIPT), "--base", str(self.d), *map(str, args)], capture_output=True, text=True, encoding="utf-8")
    def one(self): return next(iter(self.found().values()))

    def test_versions_newest_first_and_missing(self):
        self.edit("a.txt", "one", "two"); self.edit("a.txt", "two", "three", "2026-01-06T10:00:00Z"); f = self.one()
        self.assertTrue(f["missing"]); self.assertEqual([v["size"] for v in f["versions"]][0], 5); self.assertEqual(len(f["versions"]), 3)
    def test_same_content_once_and_exact_copy_wins(self):
        self.edit("a.txt", "x\ny"); self.copy("a.txt", b"x\r\ny", "2026-01-07T10:00:00Z"); f = self.one()
        self.assertEqual([(v["kind"], v["when"][:10]) for v in f["versions"]], [("exact copy", "2026-01-05")]); self.assertEqual(b.content(f["versions"][0]["place"]), b"x\r\ny")
    def test_delta_rows(self): self.copy("a.txt", b"z", "2026-01-07T10:00:00Z", "delta"); self.assertEqual(Path(self.one()["path"]).name, "a.txt")
    def test_relative_name_in_subfolder(self): self.copy("work/a.txt", b"z", "2026-01-07T10:00:00Z"); self.assertEqual(Path(self.one()["path"]), self.work / "a.txt")
    def test_current_version_is_marked(self):
        (self.work / "a.txt").write_bytes(b"two"); self.edit("a.txt", "one", "two"); f = self.one()
        self.assertFalse(f["missing"]); self.assertEqual(sorted(v["current"] for v in f["versions"]), [False, True])
    def test_save_writes_exactly(self):
        data = "é\r\n\0".encode(); self.copy("a.bin", data, "2026-01-07T10:00:00Z"); i = self.one()["versions"][0]["id"]
        r = self.cli("--save", i, "--to", self.work / "back.bin"); self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual((self.work / "back.bin").read_bytes(), data)
    def test_save_never_overwrites(self):
        (self.work / "a.txt").write_text("precious"); self.edit("a.txt", "old"); i = self.one()["versions"][0]["id"]
        r = self.cli("--save", i, "--to", self.work / "a.txt"); self.assertNotEqual(r.returncode, 0); self.assertEqual((self.work / "a.txt").read_text(), "precious")
    def test_save_refuses_odd_targets(self):
        (self.work / "a.txt").write_text("precious"); (self.work / "dir").mkdir(); self.edit("a.txt", "old"); i = self.one()["versions"][0]["id"]
        for name in ["dir", "none/x"] + (["a.txt:hidden", "NUL", "nul.txt", "COM1"] if os.name == "nt" else []):
            with self.subTest(name):
                r = self.cli("--save", i, "--to", str(self.work) + os.sep + name); self.assertNotEqual(r.returncode, 0); self.assertNotIn("Traceback", r.stderr); self.assertNotIn("Saved", r.stdout)
        self.assertEqual(sorted(os.listdir(self.work)), ["a.txt", "dir"])
    def test_show_says_when_only_a_secret_changed(self):
        (self.work / "a.txt").write_text("password=NEWpass1"); self.edit("a.txt", "password=OLDpass1"); r = self.cli("--show", self.one()["versions"][0]["id"])
        self.assertIn("DIFFERENT", r.stdout); self.assertNotIn("pass1", r.stdout)
    def test_show_same(self): (self.work / "a.txt").write_bytes(b"a\r\nb"); self.edit("a.txt", "a\nb"); self.assertIn("Same as the file now. Only the line", self.cli("--show", self.one()["versions"][0]["id"]).stdout)
    def test_name_in_any_case(self): self.edit("ReadMe.md", "x"); self.assertIn("1 file(s)", self.cli("README").stdout)
    def test_relative_without_folder(self):
        self.copy("src/a.py", b"z", "2026-01-07T10:00:00Z"); del self.rows[0]["snapshot"]["trackedFileBackups"]["src/a.py"]["realParentDir"]; f = self.one(); self.assertEqual((f["known"], f["missing"]), (False, False))
        self.rows.append({"type": "user", "cwd": str(self.work)}); self.rows.reverse(); self.assertEqual(Path(self.one()["path"]), self.work / "src/a.py")
    def test_odd_rows(self):
        self.rows += [{"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"a": {"backupFileName": 5}}}}, {"type": "file-history-delta", "trackingPath": 5, "backup": {"backupFileName": "x"}}]
        self.edit("a.txt", "x", ts="0001-01-01T00:00:00Z"); r = self.cli("a.txt"); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("date unknown", r.stdout)
    def test_show_masks_secrets(self):
        self.edit("a.txt", "token=hunter2\nold"); r = self.cli("--show", self.one()["versions"][0]["id"]); self.assertIn("-old", r.stdout); self.assertNotIn("hunter2", r.stdout)
    def test_unknown_id_missing_backup_and_bad_line(self):
        self.copy("a.txt", b"z", "2026-01-07T10:00:00Z"); (self.d / "file-history/s1/0@v1").unlink(); self.rows.append({"type": "file-history-snapshot", "snapshot": None})
        self.assertEqual(self.found(), {}); self.assertNotEqual(self.cli("--show", "nope").returncode, 0)
    def test_backup_name_cannot_leave_the_folder(self):
        (self.d / "outside").write_text("no"); self.rows.append({"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"a": {"backupFileName": "../../outside", "realParentDir": str(self.work)}}}})
        self.assertEqual(self.found(), {})

if __name__ == "__main__": unittest.main()
