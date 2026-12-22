import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
SCRIPT = Path(__file__).parents[1] / "skills/safe-to-publish/scripts/safe_to_publish.py"
sys.path.insert(0, str(SCRIPT.parent))
import safe_to_publish as p
KEY = "gh" + "p_" + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dE3fG5"      # made up, split so scanners stay quiet
NOREPLY = "1+me@users.noreply.github.com"

class Publish(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(t.cleanup); self.d = Path(t.name); self.r = self.d / "r"; self.r.mkdir(); self.git("init", "-q")
    def git(self, *a): subprocess.run(["git", "-C", str(self.r), "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "core.autocrlf=false", "-c", "user.name=me", "-c", f"user.email={NOREPLY}", *a], check=True, capture_output=True)
    def commit(self, text="x", *extra): self.git("add", "-A"); self.git(*extra, "commit", "-q", "--allow-empty", "-m", text)
    def write(self, name, text): f = self.r / name; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(text if isinstance(text, bytes) else text.encode())
    def full(self, *words): return p.scan(self.r, p.Search(["me@real.org"], words))
    def scan(self, *words): return {f["kind"]: f for f in self.full(*words)["found"]}
    def kinds(self, text, name="a.py"): return [k for k, _, _ in p.Search(["me@real.org"], ["Dupont"]).find(text, name)]
    def cli(self, *a, env=None): return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, a)], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, **(env or {})))

    def test_shapes(self):
        for text, kind in ((KEY, "access key"), ("tok_" + KEY, "access key"), ("-----BEGIN OPENSSH PRIVATE " + "KEY-----", "private key"), ("postgres://bob:s3cr3tpw@db.corp.io/x", "password in a link"), ("redis://:s3cr3tpw@db.corp.io", "password in a link"),
                           ('api_key = "k9f8s7d6f5g4"', "password or secret"), ('token: "k9f8s7d6f5g4"', "password or secret"), ('password = "abc$def$12345"', "password or secret"), ('my_example_password = "RealSecret99"', "password or secret"),
                           ('password = "myexamplePw1234"', "password or secret"), ("Authorization: Bearer k9f8s7d6f5g4k9f8s7d6f5g4", "login token"), ("write to me@real.org", "your e-mail"), ("jean@corp.fr", "e-mail"),
                           (r"C:\Users\jdoe\x", "home folder"), ("C:\\\\Users\\\\jdoe\\\\x", "home folder"), ("/home/jdoe/x", "home folder"), ("/mnt/c/Users/jdoe/x", "home folder"), ("/c/Users/jdoe/x", "home folder"), ("M. DUPONT", "your word")):
            with self.subTest(text): self.assertEqual(self.kinds(text), [kind])
    def test_settings_files_need_no_quotes(self):
        for name, text in ((".env", "DB_PASSWORD=Sup3rS3cretPw"), ("a.yml", "password: Sup3rS3cretPw"), ("a.ini", "api_key = abcd1234efgh5678ijkl"), ("a.cfg", "aws_secret_access_key = wJalrXUtnFEMIK7MDENGbPxRfiCY"), ("a.toml", 'password = "correct horse battery"')):
            with self.subTest(text): self.assertEqual(self.kinds(text, name), ["password or secret"])
        for text in ("token: ${{ secrets.TOKEN }}", "password: ${DB_PASSWORD}", "password: changeme", "secret: your-secret-1", "token: required"):
            with self.subTest(text): self.assertEqual(self.kinds(text, "a.yml"), [])
    def test_harmless(self):
        for text in ("a@example.com", NOREPLY, "git@github.com:a/b.git", "logo@2x.png", r"C:\Users\Public\x", r"C:\Users\YourName\x", "/home/runner/work", 'password = "${PASSWORD}"', 'token = os.environ["TOKEN"]', 'password = "process.env.DB_PASSWORD"',
                     'api_key = "your-api-key"', 'label(password="Enter your password")', "password = get_password()", "https://site.io/home/page", "GET /users/list", 'fetch("/home/dashboard")', "postgres://postgres:postgres@localhost:5432/db", "amqp://guest:guest@mq", "Dupontel", "Co-authored-by: Cursor <cursoragent@cursor.com>", "https://user:password@host.io"):
            with self.subTest(text): self.assertEqual(self.kinds(text), [])
    def test_deleted_file_stays_in_history(self):
        self.write("conf.txt", KEY); self.commit(); (self.r / "conf.txt").unlink(); self.commit("remove"); f = self.scan()["access key"]
        self.assertEqual(f["now"], []); self.assertRegex(f["history"][0], r"^[0-9a-f]{7,} conf\.txt:1$")
    def test_history_that_diffs_do_not_show(self):
        self.write(".gitattributes", "*.cfg -diff\n"); self.write("a.cfg", KEY); self.write("w.txt", ("k=" + KEY[::-1][:3] + " " + KEY).encode("utf-16")); self.write("n.txt", KEY.encode("utf-16-le")); self.write("b.bin", b"\0\1\2\3" * 9 + KEY.encode()); self.commit()
        for n in ("a.cfg", "w.txt", "n.txt", "b.bin"): (self.r / n).unlink()
        self.commit("remove"); places = " ".join(self.scan()["access key"]["history"])
        for n in ("a.cfg", "w.txt", "n.txt", "b.bin"): self.assertIn(n, places)
    def test_user_diff_settings_do_not_matter(self):
        self.write(".env", "X=1"); self.commit(); (self.r / ".env").unlink(); self.commit("remove"); self.git("config", "diff.noprefix", "true"); self.git("config", "diff.external", "false"); self.assertIn("risky file", self.scan())
    def test_other_branch_message_and_people(self):
        self.commit("first"); self.git("checkout", "-q", "-b", "old"); self.write("a", KEY); self.commit("call jean@corp.fr", "-c", "user.name=Marie Curieux", "-c", "user.email=me@real.org"); self.git("checkout", "-q", "-")
        f = self.scan("Marie Curieux"); self.assertEqual(set(f), {"access key", "e-mail", "your e-mail", "your word"}); self.assertEqual(f["your e-mail"]["history"], ["commit author address"])
    def test_tags_and_names(self):
        self.commit(); self.git("tag", "-a", "v1", "-m", "key " + KEY); self.assertIn("access key", self.scan()); self.git("tag", "-d", "v1"); self.git("branch", "x-" + KEY); f = self.full(); self.assertTrue(f["found"]); self.assertNotIn(KEY, json.dumps(f))
    def test_merge_only_content(self):
        self.write("a", "1"); self.commit(); self.git("checkout", "-q", "-b", "b"); self.write("b", "1"); self.commit(); self.git("checkout", "-q", "-"); self.write("c", "1"); self.commit(); self.git("merge", "-q", "--no-commit", "--no-ff", "b"); self.write("a", KEY); self.commit("m"); self.write("a", "1"); self.commit()
        places = self.scan()["access key"]["history"]; merge = subprocess.run(["git", "-C", str(self.r), "log", "--merges", "--format=%h"], capture_output=True, text=True).stdout.strip(); self.assertEqual(places, [f"{merge} a:1"])
    def test_stash_is_not_published(self):
        self.write("a", "1"); self.commit(); self.write("a", KEY); self.git("stash"); r = self.full(); self.assertEqual((r["found"], r["stash"]), ([], True))
    def test_untracked_seen_ignored_not(self):
        self.write(".gitignore", "secret/\n"); self.write("secret/a", KEY); self.assertEqual(self.scan(), {}); self.write("b", KEY); self.assertEqual(self.scan()["access key"]["now"], ["b:1 (not committed yet)"])
    def test_risky_names(self):
        for n in (".env", "a/.env.local", "id_rsa", "x.pem"): self.assertTrue(p.RISKY_FILE.search(n), n)
        for n in (".env.example", ".env.local.example", "a/.env.production.sample", "env.py", "id_rsa.pub", "schema.md"): self.assertFalse(p.RISKY_FILE.search(n), n)
    def test_nothing_secret_is_printed(self):
        self.write(f"d/{KEY}.txt", KEY + ' password = "S3cretValue99"'); self.write(f"{KEY}.pem", "x"); self.write("jean@corp.fr.csv", b"\0\1" * 9); self.commit("x " + KEY); (self.r / f"{KEY}.pem").unlink(); self.commit()
        for a in ((), ("--json",)):
            out = self.cli(self.r, *a); self.assertEqual(out.returncode, 1, out.stderr); self.assertIn("access key", out.stdout)
            for s in (KEY, "S3cretValue99", "jean@corp.fr"): self.assertNotIn(s, out.stdout + out.stderr)
    def test_your_words_are_hidden_in_names(self):
        self.write("Acme-notes.md", "x"); self.commit(); self.git("branch", "acme-client"); self.assertNotIn("acme", self.cli(self.r, "--word", "acme", "--json").stdout.lower())
    def test_control_bytes_in_messages(self):
        self.write("m", b"a\x01b\x02 " + KEY.encode()); self.git("commit", "-q", "--allow-empty", "-F", "m"); self.git("tag", "-a", "v1", "-F", "m"); (self.r / "m").unlink(); places = " ".join(self.scan()["access key"]["history"]); self.assertIn("message", places); self.assertIn("tag or branch", places)
    def test_bare_and_empty(self):
        self.assertEqual(self.cli(self.r).returncode, 0 if not self.full()["found"] else 1); self.write("a", KEY); self.commit(); subprocess.run(["git", "clone", "-q", "--bare", str(self.r), str(self.d / "b.git")], check=True, capture_output=True); self.assertTrue(p.scan(self.d / "b.git", p.Search())["found"])
    def test_long_lines(self):
        self.write("a.js", "x" * 9000 + " " + KEY); self.assertIn("access key", self.scan())
    def test_speed(self):
        self.write("a.txt", "\n".join(["aB3" * 1400] * 480) + "a." * 200_000 + "secret" * 50_000 + "\n" + "\n".join(f"user{n}@mail.net" for n in range(20_000))); t = time.time(); self.scan(); self.assertLess(time.time() - t, 15)
    def test_partial_clone_downloads_nothing(self):
        self.write("a", KEY); self.commit(); (self.r / "a").unlink(); self.commit(); self.git("config", "uploadpack.allowFilter", "true")
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", self.r.as_uri(), str(self.d / "c")], check=True, capture_output=True); r = p.scan(self.d / "c", p.Search()); self.assertEqual((r["found"], r["missing"]), ([], 1)); self.assertEqual(p.scan(self.d / "c", p.Search())["missing"], 1)
    def test_accents_and_lines(self): self.write("é.txt", "a\nb\n" + KEY); self.commit(); self.assertEqual(self.scan()["access key"]["now"], ["é.txt:3"])
    def test_exit_codes(self):
        self.assertEqual(self.cli(self.d).returncode, 2); self.assertEqual(self.cli(self.d / "none").returncode, 2); self.write("a", "x"); self.assertEqual(p.scan(self.r, p.Search())["found"], [])

if __name__ == "__main__": unittest.main()
