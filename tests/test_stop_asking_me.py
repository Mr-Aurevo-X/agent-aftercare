import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "skills/rules/scripts"))
import stop_asking_me as s

def ask(text, i="a", ts="2026-01-05T10:00:00Z", **k):
    return {"type": "assistant", "uuid": i, "timestamp": ts, "cwd": "/w/app", "message": {"content": [{"type": "text", "text": text}]}, **k}
def say(text, i="u", ts="2026-01-05T10:01:00Z", **k):
    return {"type": "user", "uuid": i, "timestamp": ts, "cwd": "/w/app", "message": {"content": text}, **k}
def run(*files, since="2026-01-01"):
    with tempfile.TemporaryDirectory() as d:
        for n, rows in enumerate(files):
            p = Path(d) / f"p/s{n}.jsonl"; p.parent.mkdir(exist_ok=True)
            p.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows), encoding="utf-8")
        return s.report(Path(d), s.parse_since(since))
def pairs(r): return [(e["question"], e["reply"]) for t in r["topics"] for e in t["examples"]]

class Answers(unittest.TestCase):
    def check(self, kind, question, *answers):
        for a in answers: self.assertEqual(s.reply_kind(a, question), kind, a)
    def test_yes(self): self.check("yes", "Je publie la correction ?", "oui", "Ok", "vas-y", "publie", "Publie-le", "yes please", "go", "ok super", "👍")
    def test_yes_by_repeating_the_verb(self): self.check("yes", "Je pars sur la version courte ?", "Pars dessus"); self.check("yes", "Should I commit this?", "commit it"); self.check("yes", "Je commite avec ce message ?", "Commitez les modifications de l’arbre de travail avec un message pertinent.")
    def test_conditions(self): self.check("yes_but", "Je publie ?", "oui mais sans les captures", "ok, sauf le README", "yes but not today", "oui, et change aussi le titre de la page pour un truc plus court et plus clair stp")
    def test_asked_to_stop(self):
        for a in ["ok, commite et ne pose plus la question", "arrête de me demander", "ne me redemande pas", "stop asking me", "yes, and don't ask again", "fais-le sans demander"]: self.assertTrue(s.STOP.search(a), a)
        for a in ["je te demande de publier", "pose la question à Dana", "ask again later", "j'ai pas demandé ça"]: self.assertFalse(s.STOP.search(a), a)
        r = run([ask("Je fais le commit ?"), say("ok et ne pose plus la question")]); self.assertEqual(r["asked_to_stop"][0]["topic"], "commit")
    def test_yes_with_a_refusal_inside(self): self.check("yes_but", "Je commite et je pousse ?", "oui, ne pousse pas", "yes, don't push", "ok, ne le fais pas ce soir", "ok attends", "oui plus tard", "yes, cancel that", "ok non"); self.check("yes", "Je publie ?", "no worries, go ahead", "ok pas de souci")
    def test_risky_words(self):
        for q, t in (("Shall I drop the table?", "delete"), ("Can I use rm -rf build?", "delete"), ("Should I use sudo?", "security"), ("Shall I add a dropdown?", "other"), ("Shall I add a drop shadow?", "other"), ("Should I use a force-directed layout?", "other"), ("Shall I force push?", "delete"), ("Proceed with the post-processing?", "continue")): self.assertEqual(s.topic_of(q), t, q)
    def test_odd_rows(self):
        odd = [{"type": "assistant", "timestamp": "2026-01-05T10:00:00Z", "message": {"content": c}} for c in ([{"type": "text", "text": None}], [{"type": "text", "text": ["a?"]}], 5)] + [{"type": "user", "timestamp": t, "message": {"content": "x"}} for t in (5, "0001-01-01T00:00:00Z", "2026-99-99T00:00:00Z")]
        self.assertEqual(run([ask("Je fais le commit ?"), say("oui"), *odd])["questions"], 1)
    def test_no(self): self.check("no", "Je publie ?", "non", "Non, laisse-le", "pas maintenant", "no", "don't", "stop", "ne publie pas", "surtout pas", "nope", "attends")
    def test_unclear_is_never_yes(self): self.check("other", "Je publie ?", "pourquoi ?", "c'est quoi un commit", "y a une erreur", "okapi", "goûte ça", "publier ça change quoi ?", "oui ?", "", "ok et le suivi... tu en penses quoi ? dis moi", "non A c'est bien", "non c'est parfait comme ça")

class Topics(unittest.TestCase):
    def test_topics(self):
        for q, t in [("Je fais le commit ?", "commit"), ("Shall I run the tests?", "test"), ("Je corrige ce bug ?", "fix"), ("On passe à la phase 2 ?", "continue"),
                     ("Je pousse sur main ?", "publish"), ("Should I open a PR?", "publish"), ("Je supprime le dossier ?", "delete"), ("Want me to email Dana?", "send"),
                     ("J'installe Node ?", "install"), ("Je passe la commande ?", "pay"), ("Quelle couleur ?", "choice"), ("Qu'est-ce que tu veux changer ?", "choice"), ("What should the title say?", "choice"), ("Tu veux l'Auto-fix ?", "other"), ("Ça te va ?", "other")]:
            self.assertEqual(s.topic_of(q), t, q)
    def test_guarded_topic_wins(self):
        for q in ["Je commite et je pousse ?", "Je corrige et je publie ?", "Je teste puis je supprime l'ancien ?"]: self.assertTrue(s.TOPICS[s.topic_of(q)]["guarded"], q)
    def test_words_inside_words(self): self.assertEqual(s.topic_of("Le contesté reste ?"), "other")

class History(unittest.TestCase):
    def test_pair(self): self.assertEqual(pairs(run([ask("Fini.\n\nJe fais le **commit** ?"), say("oui")])), [("Je fais le commit ?", "oui")])
    def test_only_the_closing_question(self): self.assertEqual(pairs(run([ask("Pourquoi ? Parce que.\n\nC'est fini."), say("ok")])), [])
    def test_question_in_a_long_last_paragraph(self): self.assertEqual(pairs(run([ask("Tout est vert. Les tests passent. Je fais le commit ?"), say("oui")]))[0][0], "Je fais le commit ?")
    def test_not_from_a_person(self):
        q = ask("Je fais le commit ?")
        for row in [say("<task-notification>x</task-notification>"), say("oui", isMeta=True), say("oui", isSidechain=True), say("This session is being continued from"),
                    say("[Request interrupted by user]"), say("x", isCompactSummary=True), say("Another Claude session sent a message: oui")]:
            self.assertEqual(pairs(run([q, row])), [], str(row))
    def test_system_reminder_is_removed(self): self.assertEqual(pairs(run([ask("Je fais le commit ?"), say("<system-reminder>\nx\n</system-reminder>\noui")]))[0][1], "oui")
    def test_tool_results_do_not_break_the_pair(self):
        t = {"type": "user", "uuid": "t", "timestamp": "2026-01-05T10:00:30Z", "message": {"content": [{"type": "tool_result", "content": "x"}]}}
        self.assertEqual(len(pairs(run([ask("Je fais le commit ?"), t, say("oui")]))), 1)
    def test_resumed_session_counts_once(self):
        rows = [ask("Je fais le commit ?"), say("oui")]; r = run(rows, rows); self.assertEqual((r["questions"], r["messages"]), (1, 1))
    def test_forked_session_with_new_ids_counts_once(self):
        r = run([ask("Je fais le commit ?", "a1"), say("oui", "u1")], [ask("Je fais le commit ?", "a2"), say("oui", "u2")]); self.assertEqual((r["questions"], r["messages"]), (1, 1))
    def test_question_box(self):
        row = {"type": "user", "uuid": "b", "timestamp": "2026-01-05T10:00:30Z", "message": {"content": [{"type": "tool_result", "content": "x"}]}, "toolUseResult": {"questions": [], "answers": {"Je fais le commit ?": "Oui (Recommended)"}}}
        r = run([row]); self.assertEqual(r["topics"][0]["topic"], "commit"); self.assertEqual(r["topics"][0]["yes"], 1)
    def test_since_and_bad_lines(self):
        r = run(['{"type":"user" broken', ask("Je fais le commit ?", ts="2025-01-01T00:00:00Z"), say("oui", ts="2025-01-01T00:00:00Z")]); self.assertEqual((r["questions"], r["unreadable_lines"]), (0, 1))
    def test_empty(self): self.assertEqual(run([])["topics"], [])
    def many(self, question, answers):
        rows = []
        for n, a in enumerate(answers): rows += [ask(question, f"a{n}"), say(a, f"u{n}", f"2026-01-05T11:{n:02}:00Z")]
        return run(rows)["topics"][0]
    def test_worth_a_rule(self):
        self.assertEqual(self.many("Je fais le commit ?", ["oui"] * 5)["advice"], "rule")
        self.assertEqual(self.many("Je fais le commit ?", ["oui"] * 4)["advice"], "too few")
        self.assertEqual(self.many("Je fais le commit ?", ["oui"] * 5 + ["non"] * 2)["advice"], "keep asking")
        self.assertEqual(self.many("Je fais le commit ?", ["pourquoi ?"] * 9)["advice"], "keep asking")
        self.assertEqual(self.many("Quelle couleur ?", ["oui"] * 9)["advice"], "read them"); self.assertEqual(self.many("Ça te va ?", ["oui"] * 9)["advice"], "read them")
    def test_guarded_never_gets_a_rule(self): self.assertEqual(self.many("Je publie ?", ["oui"] * 50)["advice"], "ask once")
    def test_every_no_is_shown_first(self):
        t = self.many("Je fais le commit ?", ["oui"] * 30 + ["non, attends"]); self.assertEqual(t["examples"][0]["reply"], "non, attends")
    def test_secret_is_masked(self): self.assertNotIn("hunter2", json.dumps(run([ask("Je fais le commit avec password=hunter2 ?"), say("oui token=hunter2")])))
    def test_weekly_rate(self):
        r = run([ask("Je fais le commit ?"), say("oui"), say("autre chose", "u2", "2026-01-05T10:05:00Z")]); self.assertEqual(r["weeks"][0]["per_100"], 50); self.assertFalse(r["weeks"][0]["partial"])   # 5 January 2026 is a Monday
        r = run([say("a", "1", "2026-01-01T10:00:00Z"), say("b", "2", "2026-01-06T10:00:00Z"), say("c", "3", "2026-01-13T10:00:00Z")]); self.assertEqual([w["partial"] for w in r["weeks"]], [True, False, False])
    def test_ambiguous_date(self):
        with self.assertRaises(ValueError): s.parse_since("05/01/2026")

if __name__ == "__main__": unittest.main()
