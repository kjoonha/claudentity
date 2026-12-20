"""What leaves the machine: the secret forms and the check every outgoing text passes."""
import time
import unittest

import learn
import share
import wiki

ENV = {"home": "C:/Users/kim", "user": "kim", "host": "KIM-PC"}
HEX = "9f8e7d6c5b4a3928" + "1706f5e4d3c2b1a0"


class TestCheck(unittest.TestCase):
    def kind(self, text):
        got = share.check(text, ENV)
        return got and got[0]

    def test_secret_forms(self):
        for t in ["DB_PASSWORD=" + "Tr0ub4dor&3", "PGPASSWORD=" + "letmein9" + " psql -h db", "api key: " + HEX,
                  "Authorization: Bearer " + HEX, u"토큰은" + "ghp_" + "a1B2" * 9, "STRIPE_TOKEN: " + HEX,
                  "https://hooks.slack.com/services/T0" + "0AAAAAA/B00BBBBBB/" + "abcdEFGHijklMNOPqrstUVWX",
                  "https://discord.com/api/webhooks/1234567890/" + "abcdEFGHijklMNOPqrstUVWX_-12",
                  '{"DB_PASSWORD": "' + 'Tr0ub4dor&3"}']:
            self.assertEqual(self.kind(t), "secret", t)

    def test_places_and_placeholders_are_no_secret_form(self):
        for t in ["the deploy token is in $DEPLOY_TOKEN", "DB_PASSWORD=${DB_PASSWORD}", "DB_PASSWORD=<password>",
                  "Authorization: Bearer <token>", "max_tokens=4096", "const token = getToken()",
                  "API_TOKEN=os.getenv('API_TOKEN')", "DB_PASSWORD = settings.DB_PASSWORD", "AUTH_TOKEN: Optional[str]",
                  "DB_PASSWORD=12345678", "the API key: required", 'headers = {"Authorization": "Bearer $TOKEN"}']:
            self.assertIsNone(wiki.secret_problem(t), t)

    def test_words_hold_a_line_without_a_value(self):
        for t in [u"스테이징 비번: abcd1234", u"DB 비밀번호는 hunter2", "the staging PIN is 4821",
                  "log in to staging as admin / admin1234", "the deploy token is in $DEPLOY_TOKEN"]:
            self.assertEqual(self.kind(t), "word", t)

    def test_this_machine(self):
        for t in ["run it in C:/Users/kim/dev/shop", r"run it in D:\work\shop", "logs are in /home/lee/logs",
                  "the db runs on 10.2.3.4", "ask kim@corp.example", "only KIM-PC has the GPU"]:
            self.assertEqual(self.kind(t), "env", t)

    def test_project_facts_pass(self):
        for t in ["Run tests with SHOP_ENV=test pytest -q", "Start the database before the tests: docker compose up db",
                  "Prices are integer cents, never floats", "src/shop/cart.py: GET /api/v1/cart returns cents",
                  u"테스트 전에 DB를 먼저 띄운다", "spinning up takes a minute", "the tokenizer is in src/lex.py",
                  "docs are at https://example.com/home/guide", "the CI runs on 8.8.8.8 and 11.2.3.4",
                  "the kimchi recipe lives in src/food.py"]:
            self.assertIsNone(share.check(t, ENV), t)

    def test_the_answer_never_holds_the_value(self):
        self.assertNotIn("Tr0ub4dor", repr(share.check("DB_PASSWORD=" + "Tr0ub4dor&3", ENV)))
        got = share.check("only KIM-PC has the GPU", {"home": "", "user": "", "host": "KIM-PC"})
        self.assertNotIn("KIM", repr(got))

    def test_the_machine_is_the_default(self):
        got = share.machine()
        self.assertEqual(sorted(got), ["home", "host", "user"])
        self.assertEqual(share.check("hello", got), None)


class TestWidenedForms(unittest.TestCase):
    def test_the_extractor_never_sees_the_value(self):
        text = u"토큰은" + "ghp_" + "a1B2" * 9 + " and DB_PASSWORD=" + "Tr0ub4dor&3 ok"
        out = learn.unshared(text)
        self.assertNotIn("a1B2", out)
        self.assertNotIn("Tr0ub4dor", out)

    def test_long_text_is_scanned_in_linear_time(self):
        for chunk in ["a" * 100000, "_TOKEN " * 15000, "a.b." * 30000, "x@" * 50000, "http" + "a" * 80000]:
            started = time.time()
            wiki.secret_problem(chunk)
            share.check(chunk, ENV)
            self.assertLess(time.time() - started, 3, chunk[:12])


if __name__ == "__main__":
    unittest.main()
