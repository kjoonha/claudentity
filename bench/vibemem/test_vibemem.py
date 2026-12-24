# python3 -m unittest bench/vibemem/test_vibemem.py: no model, no network, no docker
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import box  # noqa: E402
import history  # noqa: E402
import pick  # noqa: E402
import trial  # noqa: E402


def call(tid, command):
    return {"role": "assistant", "content": "", "reasoning_content": "why " + tid, "extra": {"actions": [{"command": command, "tool_call_id": tid}]}}


def result(tid, rc, out, info=""):
    return {"role": "tool", "tool_call_id": tid, "content": "<returncode>%d</returncode>\n<output>\n%s\n</output>" % (rc, out),
            "extra": {"returncode": rc, "raw_output": out, "exception_info": info}}


class Convert(unittest.TestCase):
    def setUp(self):
        self.records = [json.loads(l) for l in history.convert([
            {"role": "system", "content": "you are"},
            {"role": "user", "content": "<pr_description>\nConsider the following PR description:\nFix it\n</pr_description>\n<instructions>DO NOT</instructions>"},
            call("a", "ls"), result("a", 0, "x.py"), call("b", "pytest"), result("b", 1, "boom"),
            call("c", "submit"), {"role": "exit", "content": "diff --git"}], "s", 0)]

    def test_the_issue_is_the_users_only_words(self):
        self.assertEqual(self.records[0]["message"]["content"], "Fix it")
        self.assertNotIn("DO NOT", json.dumps(self.records))

    def test_every_call_has_its_result_and_a_failure_is_an_error(self):
        blocks = [b for r in self.records for b in r["message"]["content"] if isinstance(b, dict)]
        uses = [b["id"] for b in blocks if b["type"] == "tool_use"]
        results = [b for b in blocks if b["type"] == "tool_result"]
        self.assertEqual(uses, [b["tool_use_id"] for b in results])
        self.assertEqual([b["content"] for b in results], ["x.py", "Exit code 1\nboom", "(submitted)"])
        self.assertEqual([bool(b.get("is_error")) for b in results], [False, True, False])

    def test_the_records_form_one_chain(self):
        self.assertEqual([r["parentUuid"] for r in self.records], [None] + [r["uuid"] for r in self.records[:-1]])


class Rest(unittest.TestCase):
    def test_a_long_output_is_elided_as_the_original_does(self):
        self.assertIn("5 characters elided", box.observation(0, "x" * 10005))
        self.assertNotIn("elided", box.observation(0, "x" * 9999))

    def test_the_rule_picks_the_same_order_whatever_the_order_of_the_rows(self):
        rows = [{"id": "r-%d" % i, "img_mb": 500, "n_hist": 6} for i in range(9)] + [{"id": "big", "img_mb": 900, "n_hist": 6}]
        self.assertEqual(pick.order(rows), pick.order(rows[::-1]))
        self.assertNotIn("big", pick.order(rows))

    def test_the_ledger_refuses_a_call_that_could_pass_the_budget(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = trial.Ledger(os.path.join(d, "l"))
            ledger.end(ledger.start("a", 5), 23.9)
            key = ledger.start("b", 1.0)
            with self.assertRaises(trial.Budget):
                ledger.start("c", 0.2)
            ledger.end(key, 0.5)
            self.assertAlmostEqual(sum(r["usd"] for r in ledger.rows()), 24.4)

    def test_a_refusal_is_no_success(self):
        got = trial.summary([{"type": "result", "subtype": "success", "is_error": True, "stop_reason": "refusal", "total_cost_usd": 0.1}], 1)
        self.assertEqual((got["ended"], got["usd"]), ("refusal", 0.1))
        self.assertEqual(trial.summary([], 0.7)["usd"], 0.7)  # nothing known: the whole cap counts

    def test_the_environment_carries_no_session_setting_or_other_token(self):
        os.environ.update(CLAUDE_CODE_X="1", GH_TOKEN="t")
        self.addCleanup(lambda: [os.environ.pop(k) for k in ("CLAUDE_CODE_X", "GH_TOKEN")])
        with tempfile.TemporaryDirectory() as d:
            env = trial.clean_env(d)
        self.assertEqual([k for k in env if k.startswith(("CLAUDE", "GH_"))], ["CLAUDE_CONFIG_DIR"])


if __name__ == "__main__":
    unittest.main()
