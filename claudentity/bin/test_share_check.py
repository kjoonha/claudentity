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


PW = "Tr0ub4dor&3"


class TestReviewRound1(unittest.TestCase):
    def secret(self, text):
        self.assertTrue(wiki.secret_problem(text), text)
        self.assertNotIn("Tr0ub4dor", learn.unshared(text), text)

    def test_url_credentials_after_diff_marks(self):
        for lead in ["-", "+", "...", "(", "=", "> "]:
            self.secret(lead + "postgres://app:" + PW + "@db/x")

    def test_quoted_names_json_and_escaped_json(self):
        for t in ['{"Authorization": "Bearer ' + HEX + '"}', "{'Authorization': 'Bearer " + HEX + "'}",
                  '{"api_key": "' + HEX + '"}', '{"apiKey":"' + HEX + '"}', '{"password": "' + PW + '"}',
                  '{\\"DB_PASSWORD\\": \\"' + PW + '\\"}', '{"DB_PASSWORD": "' + PW + '"}']:
            got = wiki.secret_problem(t)
            self.assertTrue(got, t)
            self.assertNotIn(HEX, learn.unshared(t))
            self.assertNotIn("Tr0ub4dor", learn.unshared(t))

    def test_lower_and_mixed_case_names(self):
        for t in ["db_password=" + PW, "Db_Password: " + PW, "stripe_token=" + HEX, "dbPassword=" + PW,
                  "userPassword: " + PW, "stripeToken=" + HEX, "DB_PASS=" + PW, "apiKey = '" + "abcdefghij" + "'"]:
            self.assertTrue(wiki.secret_problem(t), t)
        for t in ["next_token = self.peek", "const token = getToken()", "max_tokens=4096", "token = tokens[i]",
                  "api_key = os.getenv('API_KEY')", "password = settings.DB_PASSWORD", "token: string",
                  "DB_PASSWORD=process.env.DB_PASSWORD", "x = config['db_password']", "secret = ${VAR}"]:
            self.assertIsNone(wiki.secret_problem(t), t)

    def test_the_gate_holds_camel_and_pass_names(self):
        for t in ["dbPassword=" + PW, "userPassword: " + PW, "stripeToken=" + HEX, "DB_PASS=" + PW,
                  "set dbPassword to hunter2 first", "the DB_PASS is hunter2"]:
            self.assertIn(share.check(t, ENV) and share.check(t, ENV)[0], ("secret", "word"), t)
        for t in ["the tokenizer is fast", "spinning up", "bypass the cache", "the passenger list"]:
            self.assertIsNone(share.check(t, ENV), t)

    def test_a_quoted_value_goes_whole(self):
        for t in ['DB_PASSWORD="Tr0ub4dor;x y,z"', "DB_PASSWORD='Tr0ub4dor;x y,z'", 'DB_PASSWORD="my Tr0ub4dor long phrase here"',
                  "DB_PASSWORD='my Tr0ub4dor long phrase here'", 'password="Tr0ub4dor with spaces"']:
            out = learn.unshared(t)
            self.assertNotIn("Tr0ub4dor", out, t)
            for piece in ["x y", "long", "phrase", "spaces", "z"]:
                if piece in t:
                    self.assertNotIn(piece, out.replace("[secret]", ""), t)

    def test_an_unclosed_quote_stops_at_the_line_end(self):
        out = learn.unshared("DB_PASSWORD='" + "Tr0ub4dor and more\nnext line stays, and so does this one")
        self.assertIn("next line stays", out)
        self.assertNotIn("Tr0ub4dor", out)

    def test_doubled_backslash_paths(self):
        for t in ["D:\\\\work\\\\shop", r"D:\work\shop", "D:/work"]:
            self.assertEqual(share.check(t, ENV)[0], "env", t)
        self.assertIsNone(share.check("see http://example.com/x and ftp://host/y", ENV))

    def test_more_credential_names(self):
        for t in ["AWS_SECRET_ACCESS_KEY=" + HEX, "DJANGO_SECRET_KEY=" + "dj4ng0" + "secretvalue", "PRIVATE_KEY=" + HEX,
                  "TOKEN=" + HEX, "SECRET=" + PW]:
            self.assertTrue(wiki.secret_problem(t), t)

    def test_more_home_paths(self):
        for t in ["cd /c/Users/lee/dev", "cd /mnt/c/Users/lee/dev", "docker run -v/home/lee:/x img",
                  "docker run -v /home/lee:/x img"]:
            self.assertEqual(share.check(t, ENV)[0], "env", t)

    def test_new_patterns_are_linear(self):
        chunks = ["_TOKEN=a" * 20000, "_TOKEN=a.a" * 20000, "_TOKEN='" + "a" * 100000, "_TOKEN=\"'" * 20000,
                  "apiKey" * 30000, "Password" * 20000, "-" * 100000 + "postgres://", "-postgres" * 20000,
                  "Authorization: " * 8000, "Authorization: Bearer " * 8000, "dbPass" * 30000, "_pass" * 30000,
                  "/c/Users" * 20000, "/mnt/c" * 30000, "D:" * 50000, "_TOKEN=" + "a" * 50000 + "(",
                  "api_key=" + "a1" * 100000 + " ", "_token=" + "aaaa" * 100000]
        for chunk in chunks:
            chunk = chunk[:60000]
            started = time.time()
            wiki.secret_problem(chunk)
            learn.unshared(chunk)
            share.check(chunk, ENV)
            self.assertLess(time.time() - started, 10, chunk[:14])


class TestWidenedForms(unittest.TestCase):
    def test_the_extractor_never_sees_the_value(self):
        text = u"토큰은" + "ghp_" + "a1B2" * 9 + " and DB_PASSWORD=" + "Tr0ub4dor&3 ok"
        out = learn.unshared(text)
        self.assertNotIn("a1B2", out)
        self.assertNotIn("Tr0ub4dor", out)

    def test_long_text_is_scanned_in_linear_time(self):
        for chunk in ["a" * 100000, "_TOKEN " * 15000, "a.b." * 30000, "x@" * 50000, "http" + "a" * 80000]:
            chunk = chunk[:60000]
            started = time.time()
            wiki.secret_problem(chunk)
            share.check(chunk, ENV)
            self.assertLess(time.time() - started, 10, chunk[:12])


if __name__ == "__main__":
    unittest.main()
