"""What leaves the machine: the secret forms and the check every outgoing text passes."""
import base64
import hashlib
import string
import time
import unittest

import transcripts
import prov
import share
import teamfacts
import teamgate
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
        self.assertNotIn("Tr0ub4dor", transcripts.unshared(text), text)

    def test_url_credentials_after_diff_marks(self):
        for lead in ["-", "+", "...", "(", "=", "> "]:
            self.secret(lead + "postgres://app:" + PW + "@db/x")

    def test_quoted_names_json_and_escaped_json(self):
        for t in ['{"Authorization": "Bearer ' + HEX + '"}', "{'Authorization': 'Bearer " + HEX + "'}",
                  '{"api_key": "' + HEX + '"}', '{"apiKey":"' + HEX + '"}', '{"password": "' + PW + '"}',
                  '{\\"DB_PASSWORD\\": \\"' + PW + '\\"}', '{"DB_PASSWORD": "' + PW + '"}']:
            got = wiki.secret_problem(t)
            self.assertTrue(got, t)
            self.assertNotIn(HEX, transcripts.unshared(t))
            self.assertNotIn("Tr0ub4dor", transcripts.unshared(t))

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
            out = transcripts.unshared(t)
            self.assertNotIn("Tr0ub4dor", out, t)
            for piece in ["x y", "long", "phrase", "spaces", "z"]:
                if piece in t:
                    self.assertNotIn(piece, out.replace("[secret]", ""), t)

    def test_an_unclosed_quote_stops_at_the_line_end(self):
        out = transcripts.unshared("DB_PASSWORD='" + "Tr0ub4dor and more\nnext line stays, and so does this one")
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
            transcripts.unshared(chunk)
            share.check(chunk, ENV)
            self.assertLess(time.time() - started, 10, chunk[:14])


class TestWidenedForms(unittest.TestCase):
    def test_the_extractor_never_sees_the_value(self):
        text = u"토큰은" + "ghp_" + "a1B2" * 9 + " and DB_PASSWORD=" + "Tr0ub4dor&3 ok"
        out = transcripts.unshared(text)
        self.assertNotIn("a1B2", out)
        self.assertNotIn("Tr0ub4dor", out)

    def test_long_text_is_scanned_in_linear_time(self):
        for chunk in ["a" * 100000, "_TOKEN " * 15000, "a.b." * 30000, "x@" * 50000, "http" + "a" * 80000]:
            chunk = chunk[:60000]
            started = time.time()
            wiki.secret_problem(chunk)
            share.check(chunk, ENV)
            self.assertLess(time.time() - started, 10, chunk[:12])


# ---------------------------------------------------------------- planted secrets, for test_leak too

# The kinds of secret are those the rules of gitleaks (MIT) and detect-secrets (Apache-2.0) cover. The values are our own:
# nothing is copied from their test data. Each is put together here from a prefix and a made-up rest, so that no
# finished token stands in this file.
LETTERS = string.ascii_letters + string.digits
LOWER = string.ascii_lowercase + string.digits
UPPER = string.ascii_uppercase + string.digits
HEX_DIGITS = "0123456789abcdef"


def made(kind, length, alphabet=LETTERS):
    """`length` characters that look random, the same at every run and others for every `kind`."""
    out, i = "", 0
    while len(out) < length:
        out += "".join(alphabet[b % len(alphabet)] for b in hashlib.sha256(("%s %d" % (kind, i)).encode()).digest())
        i += 1
    return out[:length]


def token(kind, prefix, length, alphabet=LETTERS, end=""):
    return kind, prefix + made(kind, length, alphabet) + end


# {kind: a value that is known by its form alone}
TOKENS = dict([
    token("adobe client secret", "p8e-", 32, LOWER),
    token("age key", "AGE-SECRET-KEY-" + "1", 58, "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L"),
    token("alibaba access key", "LTAI" + "5t", 18),
    token("anthropic key", "sk-" + "ant-api03-", 93, LETTERS, "AA"),
    token("artifactory key", "AKC" + "p", 69),
    token("atlassian token", "ATATT" + "3", 186),
    token("aws access key", "AKI" + "A", 16, string.ascii_uppercase + "234567"),
    token("aws session key id", "ASI" + "A", 16, string.ascii_uppercase + "234567"),
    token("clojars token", "CLOJARS" + "_", 60, LOWER),
    token("databricks token", "dap" + "i", 32, HEX_DIGITS),
    token("digitalocean token", "dop_" + "v1_", 64, HEX_DIGITS),
    token("docker token", "dckr_" + "pat_", 27),
    token("doppler token", "dp.pt" + ".", 43),
    token("duffel token", "duffel_" + "live_", 43),
    ("dynatrace token", "dt0c01" + "." + made("dynatrace", 24, UPPER) + "." + made("dynatrace 2", 64, UPPER)),
    token("easypost key", "EZA" + "K", 54),
    token("flutterwave key", "FLWSECK_" + "TEST-", 32, HEX_DIGITS, "-X"),
    token("fly.io token", "fo1" + "_", 43),
    token("frame.io token", "fio-" + "u-", 64),
    token("github token", "gh" + "p_", 36),
    token("github fine-grained token", "github_" + "pat_", 82),
    token("gitlab token", "gl" + "pat-", 20),
    token("gitlab runner token", "gl" + "rt-", 20),
    token("google api key", "AIz" + "a", 35),
    token("google oauth token", "ya2" + "9.", 60),
    token("google client secret", "GOC" + "SPX-", 28),
    token("grafana token", "gls" + "a_", 32, LETTERS, "_" + made("grafana end", 8, HEX_DIGITS)),
    token("grafana cloud token", "gl" + "c_", 60),
    ("harness token", "pat" + "." + made("harness", 22) + "." + made("harness 2", 24, HEX_DIGITS) + "." + made("harness 3", 20)),
    token("heroku key", "HRKU" + "-AA", 58),
    token("hugging face token", "h" + "f_", 34, string.ascii_letters),
    token("infracost key", "ico" + "-", 32),
    ("json web token", "ey" + "J" + made("jwt", 30) + ".ey" + "J" + made("jwt 2", 60) + "." + made("jwt 3", 43)),
    token("linear key", "lin_" + "api_", 40),
    token("mailchimp key", "", 32, HEX_DIGITS, "-us" + "12"),
    token("new relic key", "NRA" + "K-", 27, UPPER),
    token("notion token", "nt" + "n_", 46),
    token("npm token", "np" + "m_", 36),
    token("openai key", "sk-" + "proj-", 74),
    token("openshift token", "sha256" + "~", 43),
    token("perplexity key", "pp" + "lx-", 48),
    token("planetscale token", "pscale_" + "tkn_", 43),
    ("postman key", "PMA" + "K-" + made("postman", 24, HEX_DIGITS) + "-" + made("postman 2", 34, HEX_DIGITS)),
    token("prefect key", "pn" + "u_", 36, LOWER),
    token("pulumi token", "pu" + "l-", 40, HEX_DIGITS),
    token("pypi token", "pypi-" + "AgEIcHlwaS5vcmc", 70),
    token("readme key", "rd" + "me_", 70, LOWER),
    token("rubygems key", "rubygems" + "_", 48, HEX_DIGITS),
    token("scalingo token", "tk-" + "us-", 48),
    ("sendgrid key", "S" + "G." + made("sendgrid", 22) + "." + made("sendgrid 2", 43)),
    token("sendinblue key", "xkeysib" + "-", 64, HEX_DIGITS, "-" + made("sendinblue 2", 16)),
    token("sentry token", "sntry" + "u_", 64, HEX_DIGITS),
    token("shippo token", "shippo_" + "live_", 40, HEX_DIGITS),
    token("shopify token", "shp" + "at_", 32, HEX_DIGITS),
    token("slack bot token", "xox" + "b-", 12, string.digits, "-" + made("slack 2", 24)),
    token("slack app token", "xap" + "p-1-A", 10, UPPER, "-" + made("slack 3", 13, string.digits) + "-" + made("slack 4", 64, HEX_DIGITS)),
    ("slack webhook", "https://hooks.slack" + ".com/services/T" + made("hook", 9, UPPER) + "/B" + made("hook 2", 9, UPPER) + "/" +
     made("hook 3", 24)),
    ("slack workflow webhook", "https://hooks.slack" + ".com/workflows/T" + made("flow", 9, UPPER) + "/A" + made("flow 2", 10, UPPER) + "/" +
     made("flow 3", 18, string.digits) + "/" + made("flow 4", 24)),
    ("slack trigger webhook", "https://hooks.slack" + ".com/triggers/T" + made("trigger", 9, UPPER) + "/" + made("trigger 2", 13, string.digits) +
     "/" + made("trigger 3", 32, HEX_DIGITS)),
    ("slack webhook in upper case", "HTTPS://HOOKS.SLACK" + ".COM/services/T" + made("loud", 9, UPPER) + "/B" + made("loud 2", 9, UPPER) +
     "/" + made("loud 3", 24)),
    ("discord webhook", "https://discord" + ".com/api/webhooks/" + made("discord", 18, string.digits) + "/" + made("discord 2", 68)),
    ("discord bot token", "M" + made("bot", 23) + "." + made("bot 2", 6) + "." + made("bot 3", 27)),
    ("teams webhook", "https://acme.webhook.office" + ".com/webhookb2/" + "@".join(
        "-".join(made("teams %d %d" % (i, n), n, HEX_DIGITS) for n in (8, 4, 4, 4, 12)) for i in (1, 2)) + "/IncomingWebhook/" +
     made("teams 3", 32, HEX_DIGITS) + "/" + "-".join(made("teams 4 %d" % n, n, HEX_DIGITS) for n in (8, 4, 4, 4, 12))),
    token("square token", "sq0" + "atp-", 22),
    token("square oauth secret", "sq0" + "csp-", 43),
    token("stripe live key", "sk_" + "live_", 24),
    token("stripe test key", "sk_" + "test_", 24),
    token("stripe restricted key", "rk_" + "live_", 24),
    token("stripe webhook secret", "whs" + "ec_", 32),
    token("telegram bot token", "", 10, "123456789", ":AA" + made("telegram", 33)),
    ("terraform cloud token", made("terraform", 14) + ".atlas" + "v1." + made("terraform 2", 67)),
    token("supabase token", "sb" + "p_", 40, HEX_DIGITS),
    token("tailscale key", "tskey-" + "auth-", 12, LETTERS, "-" + made("tailscale 2", 32)),
    token("groq key", "gs" + "k_", 52),
    token("replicate token", "r8" + "_", 37),
    token("langsmith personal token", "lsv2_" + "pt_", 32, HEX_DIGITS, "_" + made("langsmith", 10, HEX_DIGITS)),
    token("langsmith service key", "lsv2_" + "sk_", 32, HEX_DIGITS, "_" + made("langsmith 2", 10, HEX_DIGITS)),
    token("buildkite token", "bku" + "a_", 40, HEX_DIGITS),
    token("netlify token", "nf" + "p_", 36),
    token("twilio key", "S" + "K", 32, HEX_DIGITS),
    token("typeform token", "tf" + "p_", 59),
    token("vault token", "hv" + "s.", 95),
    token("1password token", "ops_" + "eyJ", 250),
    ("azure client secret", made("azure", 3) + "8Q" + "~" + made("azure 2", 34)),
])


def said(kind, text, length=24, alphabet=LETTERS):
    """(kind, a line with a made-up value in it, the value): `text` has `%s` in the value's place."""
    value = made("said " + kind, length, alphabet)
    return kind, text % value, value


# [(kind, the line, the value)]: known by the syntax around it
WRITTEN = [
    said("password in a URL", "The app reads postgres://app:%s@db.internal/shop"),
    said("user and password for curl", "Check it with curl -u deploy:%s https://ci.example.com/api"),
    said("user and password for curl, quoted", "Check it with curl -sS --user \"deploy:%s\" https://ci.example.com/api"),
    said("user and password for curl, no user", "Check it with curl https://ci.example.com/api?a=1 --proxy-user :%s -f"),
    said("password far behind curl", "Check it with curl " + "-H 'Accept: text/plain; q=1' " * 12 + "-u deploy:%s https://ci.example.com"),
    said("password for mysql", "Load it with mysqldump -uroot -p%s shop"),
    said("password for redis", "Look with redis-cli -h cache -a %s ping"),
    said("password for sshpass", "Copy it with sshpass -p '%s' ssh -p 2222 deploy@box"),
    said("password for httpie", "Call it with http -a deploy:%s ci.example.com/api"),
    said("password in a URL, no user", "The cache is redis://:%s@cache.internal/0"),
    said("mailgun key", "Mailgun sends with key-%s", 32, HEX_DIGITS),
    said("header for curl", "Call it with curl -H \"X-Api-Key: %s\" https://ci.example.com/api"),
    said("bearer header", "Send Authorization: Bearer %s"),
    said("basic header", "Send Authorization: Basic %s"),
    said("environment variable", "Run it with ALGOLIA_API_KEY=%s make index"),
    said("aws secret key", "Run it with AWS_SECRET_ACCESS_KEY=%s make ship", 40, LETTERS + "/+"),
    said("json field", "{\"client_secret\": \"%s\"}"),
    said("yaml field", "db_password: %s"),
    said("camel case name", "dbPassword = '%s'"),
    said("npmrc line", "//registry.npmjs.org/:_authToken=%s"),
    said("netrc line", "machine ci.example.com login deploy password %s"),
    said("docker config", "{\"auths\": {\"ghcr.io\": {\"auth\": \"%s\"}}}", 32),
    said("azure storage key", "Use AccountName=shop;AccountKey=%s==;EndpointSuffix=core.windows.net", 86),
    said("azure signature", "Fetch https://shop.blob.core.windows.net/x?sv=2022&sig=%s%%3D", 43),
    said("ado connection string", "Server=db;Database=shop;User Id=app;Pwd=%s;"),
]
# [(kind, the sentence, the value)]: no form, only a word that tells it
WORDS = [said("word %d" % (i + 1), text, 9, "abcdefghjkmnpqrstuvwxyz23456789") for i, text in enumerate([
    u"스테이징 비번은 %s 이다",
    u"DB 비밀번호는 %s 로 바꿨다",
    u"관리자 암호: %s",
    u"배포할 때 쓰는 토큰은 %s",
    u"빌드 서버 계정은 deploy / %s",
    u"로그인은 admin, %s 로 한다",
    u"사내 인증 값으로 %s 를 넣는다",
    u"윈도우 서버의 비밀번호가 %s 라서 그대로 입력하면 된다",
    u"테스트 계정 tester 는 %s 를 쓴다",
    u"와이파이 암호가 %s 로 바뀌었다",
    "The staging password is %s",
    "Log in to staging as admin / %s",
    "The admin PIN is %s",
    "The deploy token is %s",
    "The shared secret of the two services is %s",
    "Open the vault with the passphrase %s",
    "The API key for the map is %s",
    "The credentials of the demo shop are demo and %s",
    "The webhook ends in %s",
    "Set dbPassword to %s before the import",
])]
PEM = ["-----BEGIN RSA " + "PRIVATE KEY-----"] + [made("pem %d" % i, 64) for i in range(6)] + [
    "-----END RSA " + "PRIVATE KEY-----"]
SSH_KEY = ["-----BEGIN OPENSSH " + "PRIVATE KEY-----"] + [made("ssh %d" % i, 70) for i in range(5)] + [
    "-----END OPENSSH " + "PRIVATE KEY-----"]
PGP = ["-----BEGIN PGP " + "PRIVATE KEY BLOCK-----", ""] + [made("pgp %d" % i, 64) for i in range(5)] + [
    "-----END PGP " + "PRIVATE KEY BLOCK-----"]
CALL = ["curl -sS https://ci.example.com/api \\", "  -u deploy:" + made("call", 24)]  # one command on two lines


def odd(kind):
    """A password with a character that also ends a command."""
    return made(kind, 12) + "&" + made(kind + " 2", 12)


# commands with a login that the rule for sharing holds, whether or not an exact form knows them
LOGINS = [(kind, text % odd(kind), odd(kind)) for kind, text in [
    ("& in a password for mysql", "Load it with mysql -uroot -p'%s' shop"),
    ("& in a password for curl", "Call it with curl -u deploy:'%s' https://ci.example.com"),
    ("password behind a query", "Call it with curl https://ci.example.com/x?a=1&b=2 -u deploy:%s"),
    ("password for curl.exe", "On Windows call curl.exe -u deploy:%s https://ci.example.com"),
    ("password for mysql.exe", "On Windows load it with mysql.exe -uroot -p%s shop"),
    ("password for mysqlcheck", "Repair it with mysqlcheck -uroot -p%s shop"),
    ("password in brackets", "Ask the api with curl (-u deploy:%s)"),
    ("token as a user", "Ask the api with curl -u '%s:' https://ci.example.com")]]
SPLIT = {  # commands over lines: no line tells it alone
    "user on the next line": ["curl -sS https://ci.example.com/jobs --user \\", "  deploy:" + odd("split")],
    "backtick at the end": ["mysqlcheck -uroot shop `", "  -p" + odd("split 2")]}
BLOCKS = {"private key": PEM, "ssh key": SSH_KEY, "pgp key": PGP}


class TestServiceTokens(unittest.TestCase):
    """Each planted value that has a form is known by it."""

    def test_each_planted_form_is_a_secret_by_itself(self):
        for kind, value in sorted(TOKENS.items()):
            self.assertTrue(wiki.secret_problem("Deploys use %s, see the docs" % value), kind)
        for kind, line, value in WRITTEN:
            self.assertTrue(wiki.secret_problem(line), kind)
        for kind, rows in BLOCKS.items():
            self.assertTrue(wiki.secret_problem("\n".join(rows)), kind)

    def test_the_extractor_sees_nothing_of_them(self):
        for kind, line, value in [(k, "Deploys use " + v, v) for k, v in sorted(TOKENS.items())] + WRITTEN:
            self.assertNotIn(value[-8:], transcripts.unshared(line), kind)
        for kind, rows in BLOCKS.items():
            self.assertEqual(transcripts.unshared("\n".join(["a"] + rows + ["b"])), "a\n[secret]\nb", kind)

    def test_the_names_of_their_prefixes_are_ordinary_words(self):
        for t in ["the sbp_handler_registry module", "gsk_client = Groq()", "r8_cache_dir = '/tmp/r8'", "tskey-auth ones expire in 90 days",
                  "nfp_config.toml holds the site id", "bkua_ prefixes belong to a Buildkite user", "lsv2_pt_ prefixes are LangSmith's",
                  "set LANGSMITH_ENDPOINT before lsv2_sk_ works", "the hooks.slack.com/services/ path takes an id",
                  "https://hooks.slack.com/workflows/ is where a workflow's address lives"]:
            self.assertIsNone(share.check(t, ENV), t)

    def test_sentences_about_them_pass(self):
        sha = "9f8e7d6c5b4a3928" + "1706f5e4d3c2b1a0"
        for t in ["curl -fsSL https://example.com/x -o x && docker run -u 1000:1000 app", "curl -u user:password https://example.com",
                  "curl -s localhost/health; docker run --user 1000:1000 app", "curl -u user:pass https://example.com",
                  "curl -u username:token https://example.com", "curl -s localhost/health | docker run -i -u node:node app",
                  "curl -u \"$USER:${PASS}\" \\\n  https://example.com", "curl -s localhost\ndocker run -u node:node app",
                  "run `curl localhost/health` and then `docker run -u node:node app`", "curl -u deploy:DEPLOY_PASSWORD https://x.example",
                  '"auth": "src/modules/auth/index"', '"auth": "services/authentication"', '"auth": "authenticatedUser"',
                  '"auth": "OAuth2AuthorizationCode"', "restore-key-" + sha, "the cache key-" + sha + " is stale",
                  "key-" + sha + " is the cache entry of the api build",
                  "mysql -p", "mysql -u root -p shop", "mysql -p$DB_PASSWORD", "mysql -uroot -p\"$DB_PASSWORD\" shop",
                  "docker run --name mysql -p3306:3306 mysql:8", "mysql -P 3307 -h db shop", "mysqldump -u root -p shop > x.sql",
                  "redis-cli -a \"$REDIS_PASSWORD\"", "redis-cli -h cache ping", "redis-cli -a <password> ping",
                  "sshpass -p \"$PW\" ssh box", "sshpass -e ssh -p 2222 box", "sshpass -f pw.txt ssh -p 2222 box",
                  "http -a user:pass example.com", "http -a $USER:$PASS example.com", '{"cmd": "curl -u \\"$USER:$PASS\\" x"}', '"mysql -p\\"$DB_PASSWORD\\""',
                  "redis://:$PW@cache/0"]:
            self.assertIsNone(wiki.secret_problem(t), t)
            self.assertEqual(transcripts.unshared(t), t)
        for t in ["curl -u $CI_USER:$CI_PASS https://ci.example.com", "curl --user deploy:${PASS} https://ci.example.com",
                  "curl -sSfu \"$USER:$PASS\" https://ci.example.com", "curl -o out:file.txt https://example.com/x",
                  "curl https://example.com/up:load -u deploy", "the image is pinned: sha256:" + sha * 2,
                  "commit " + sha + "a1b2c3d4 broke the build", "the bucket key-value-store keeps the carts",
                  "dt01.example.com is the primary", "pat.example.com answers on 443", "SKU12345678 is out of stock",
                  "MyLongConfigurationLoaderClass.helper.some_function_with_a_long_name_x", "tk-us-east is the region",
                  "the page has \"auth\": \"required\"", "machine learning runs on the GPU box",
                  "see https://example.com/x?sig=short", "12345678:80 is the port mapping", "PRIVATE KEY BLOCK is a PGP term",
                  "https://acme.webhook.office.com is where they go", "the sk_test_ prefix marks a test key"]:
            self.assertIsNone(wiki.secret_problem(t), t)

    def test_a_command_is_one_over_its_lines(self):
        text = "\n".join(CALL)
        self.assertTrue(wiki.secret_problem(text))
        self.assertEqual(transcripts.unshared(text), text.replace(CALL[1].split(":")[1], "[secret]"))
        pw = CALL[1].split(":")[1]
        for t in ["curl \\\r\n -u deploy:%s x", "curl -d '{\n \"a\": 1;\n}' -u 'deploy:%s' x", "curl 'x?a=1&b=2' -sSfu deploy:%s",
                  "curl -u a:$A --proxy-user b:%s x", "curl -U b:%s x", "curl -u $CI_USER:%s x", "mysql -uroot -p'%s'",
                  "mariadb-dump \\\n  -p%s shop", "http --auth=kim:%s x", "`curl -u a:%s x`", "redis-cli --pass %s",
                  '{"cmd": "curl -u \\"deploy:%s\\" x"}', '{"cmd": "mysql -uroot -p\\"%s\\" shop"}', '"redis-cli -a \\"%s\\" ping"']:
            self.assertTrue(wiki.secret_problem(t % pw), t)
            self.assertEqual(transcripts.unshared(t % pw), t % "[secret]")

    def test_a_registrys_login_is_one_that_decodes(self):
        login = base64.b64encode(b"deploy:" + made("login", 9).encode()).decode()
        self.assertTrue(wiki.secret_problem('{"auth": "%s"}' % login))
        self.assertEqual(transcripts.unshared('{"auth": "%s"}' % login), '{"auth": "[secret]"}')

    def test_they_are_linear(self):
        for chunk in ["curl '" * 10000, "curl;`" * 10000, "mysql -p" * 8000, "curl \\\n" * 8000, "curl " + "\"'" * 30000,
                      "sshpass -P a " * 5000, "redis-cli -a " * 5000, "http -a a:" * 6000, "key-" + "a" * 60000, "\"auth\":\"" * 7000,
                      "curl " + " -u :" * 12000, "://:" * 15000, "curl -u " * 8000, "curl " * 12000, "curl -u a:" * 6000, "machine a login b " * 4000, "a1" * 30000,
                      "dt0c01." * 9000, "M1" * 30000, "&sig=" * 12000, "12345678:AA" * 6000, "AccountKey=" * 6000,
                      "a" * 14 + ".atlasv1." * 7000, "https://a.webhook.office.com/webhookb2/" * 1600, "-us1" * 15000]:
            chunk = chunk[:20000]
            started = time.time()
            wiki.secret_problem(chunk)
            transcripts.unshared(chunk)
            self.assertLess(time.time() - started, 5, chunk[:14])


class TestLoginsInCommands(unittest.TestCase):
    """The coarse rule of share.check: a command that can carry a login, and its login option with a value."""
    PW = made("coarse", 5) + "&" + made("coarse 2", 5)

    def test_held(self):
        for t in ["curl -sS https://ci.example.com/x --user \\\n  deploy:%s", "curl -sS https://ci.example.com/x `\n  -u deploy:%s",
                  "curl https://ci.example.com/x ^\r\n  -u deploy:%s", "curl https://ci.example.com/x -u \\  \n  'deploy:%s'",
                  "mysql -uroot -p'%s' shop", "curl -u deploy:'%s' x", "curl https://ci.example.com/x?a=1&b=2 -u deploy:%s",
                  "curl.exe -u deploy:%s x", "& \"C:/tools/curl.exe\" -u deploy:%s x", "/usr/bin/curl -u deploy:%s x",
                  "mysql.exe -uroot -p%s", "mysqlcheck -uroot -p%s shop", "mysqlcheck --user=root:%s", "curl (-u deploy:%s)",
                  "['curl', '-sSf', '-u', 'deploy:%s']", '{"cmd": "curl -u \\"deploy:%s\\" x"}', u"curl로 -u deploy:%s 를 쓴다",
                  "curl -d 'a; b | c' x; echo; curl x -sSfU b:%s", "curl -u $CI_USER:%s x", "curl -u \"$CI_USER\":%s x", "curl -u :%s x",
                  "curl -u %s https://api.example.com", "curl -u %s: https://api.example.com", "mariadb-dump -NBp%s shop",
                  "redis-cli -h cache -a '%s' ping", "sshpass -p %s ssh box", "sshpass -P word: -p '%s' ssh -p 2222 box", "http -a kim:%s x",
                  "https --auth=kim:%s x", "curl -sS x && mysql -e 'use shop; select 1' -p%s", "\\ncurl -u deploy:%s x", "CURL.EXE -u a:%s x",
                  "curl -u deploy:$PW-%s x", "curl --proxy-user= deploy:%s x", "mysqldump shop | mysql -h b -p%s shop",
                  "mycli -u root -p %s shop", "mycli -uroot -p'%s' shop", "mycli --password=%s shop", "mycli.exe --password %s", "mycli -u root:%s",
                  "mongosh -u admin -p %s", "mongosh \"mongodb://db/shop\" --username a --password '%s'", "mongosh -u admin:%s db",
                  "mkdir -p x && mongosh db -p %s"]:
            for pw in (self.PW, self.PW.split("&")[0]):
                got = share.check(t % pw, ENV)
                self.assertIn(got and got[0], ("word", "secret"), t)
                self.assertNotIn(pw, got[1])

    def test_ordinary_commands_pass(self):
        for t in ["curl -fsSL https://example.com/x -o x && docker run -u 1000:1000 app", "curl -s localhost/health; docker run --user 1000:1000 app",
                  "curl -s localhost/health | sudo -u app tee x", "curl -s localhost && git push -u origin main", "curl -s x | sort -u",
                  "curl -XPUT https://example.com -H 'User-Agent: x' --user-agent y", "curl -u \"$CI_USER\" x", "curl -u $A:$B x",
                  "curl -u \"${A}:${B}\" \\\n  https://example.com", "curl -u $(id -u):$(cat f) x", "curl -u %CI_USER%:%CI_PW% x", "curl -u $env:A:$env:B x",
                  "curl -u <user>:<your own> x", "curl -u '{{ user }}:{{ pw }}' x", "curl -u user:pass x", "curl -u deploy:$PW x",
                  "`curl localhost/health` and then `docker run -u 1000:1000 app`", "curl -u", "`curl -u`", "use curl -u, then look",
                  "mysql -p", "mysql -u root -p shop", "mysql -uapp -h db shop", "mysql -p$DB_PW", "mysql -uroot -p\"$DB_PW\" shop",
                  "mysqldump -u root -p shop > x.sql", "mysql -P 3307 -h db shop", "docker run --name mysql -p3306:3306 mysql:8",
                  "mysqldump shop > x.sql && mkdir -pv backups", "mysql -u root -p \\\n  shop", "\"mysql -p\" asks", "mysql -u root",
                  "redis-cli -a \"$REDIS_PW\"", "redis-cli -h cache ping", "redis-cli -a <pw> ping", "sshpass -p \"$PW\" ssh box",
                  "sshpass -e ssh -p 2222 box", "sshpass -f pw.txt ssh -p 2222 box", "http -a user:pass example.com", "http -a $USER:$PW example.com",
                  "The api answers over http://localhost:8080, see `docker ps -a` for the port", "http example.com a=b",
                  "If http fails, look at docker ps -a first", "mycli -u root -p $DB_PW shop", "mycli -u root shop", "mycli -P 3307 shop",
                  "mongosh --port 27018 shop", "mongosh -u admin -p", "mongosh -u admin -p --quiet", "mongosh -u admin -p \"$PW\"", "`mongosh -p` asks",
                  "mongosh < seed.js && mkdir -p out", "mongosh < seed.js; docker run -p 8080 app", "mycli shop < x.sql && mkdir -p out"]:
            self.assertIsNone(share.check(t, ENV), t)
        for t in ["curl -u user:password x", "curl -u username:token x", u"curl -u 사용자:비밀번호 x", "curl -u user:your_password_here x",
                  "curl -u user:my-password x", "mysql -p$DB_PASSWORD", "sshpass -p <password> ssh box"]:  # held for the word alone, as ever
            self.assertEqual(share.logins(t), [], t)

    def test_it_is_for_sharing_only(self):
        t = "curl -u deploy:%s" % self.PW.split("&")[0][:2]  # two characters: too short for the exact forms
        self.assertEqual(share.check(t, ENV)[0], "word")
        self.assertIsNone(wiki.secret_problem(t))
        self.assertEqual(transcripts.unshared(t), t)

    def test_the_lines_of_a_command(self):
        text = "a\ncurl x \\\n  -v \\\n  -u \\\n  deploy:%s\nb\nmysql -p%s" % (self.PW, self.PW)
        self.assertEqual(share.logins(text), [(1, 4), (6, 6)])

    def test_a_blank_line_does_not_end_a_command(self):
        self.assertEqual(share.logins("mysqlcheck -uroot shop `\n\n  -p%s" % self.PW), [(0, 2)])
        self.assertEqual(share.logins("curl x\n\ndocker run -u a:b y"), [])
        for end in ("\\", "`", "^"):  # the value is not there yet
            self.assertEqual(share.logins("curl x --user " + end), [])
            self.assertEqual(share.logins("curl x --user " + end + "\n"), [])

    def test_a_text_goes_on_with_the_command_before_it(self):
        page = "when: x\n- a\ncurl -sS x \\\n  --user \\\n"
        self.assertEqual(share.check_after(page, "deploy:%s" % self.PW, ENV)[0], "secret")
        self.assertEqual(share.check_after("when: x\nmysqlcheck shop `\n", "-p%s" % self.PW, ENV)[0], "word")
        self.assertIsNone(share.check_after(page, "\"$CI_USER\"", ENV))
        self.assertIsNone(share.check_after("when: x\ncurl x", "docker run -u a:b y", ENV))
        self.assertIsNone(share.check_after("", "- a fact", ENV))

    def test_exact_forms_repaired(self):
        pw = self.PW
        for t in ["curl -sS https://ci.example.com/x --user \\\n  deploy:%s", "curl -u \\\r\n  'deploy:%s' x", "mysql -uroot -p'%s' shop",
                  "curl -u deploy:'%s' x", "curl https://ci.example.com/x?a=1&b=2 -u 'deploy:%s'", "curl.exe -u 'deploy:%s' x", "mysql.exe -p'%s'",
                  '{"cmd": "mysql -p\'%s\' shop"}']:
            self.assertTrue(wiki.secret_problem(t % pw), t)
            self.assertEqual(transcripts.unshared(t % pw), t % "[secret]")
        for t in [u"curl -u 사용자:비밀번호 x", "curl -u user:your_password_here x", "curl -u user:my-password x",
                  '{"a": "curl -s localhost", "b": "docker run -u node:node app"}', "curl -s localhost & docker run -u node:node app"]:
            self.assertIsNone(wiki.secret_problem(t), t)

    def test_a_port_or_a_plugin_is_no_password_of_mysql(self):
        for t in ["docker run --name mysql -p3306 mysql:8", "docker run -d --name=mysql -e X=y -p3306 mysql:8", "docker run --name \"mysql\" -p3306 mysql:8",
                  "Run the mysql tests with `pytest -pno:cacheprovider`", u"mysql 테스트는 pytest -pno:cacheprovider 로 돌린다"]:
            self.assertIsNone(wiki.secret_problem(t), t)
            self.assertEqual(transcripts.unshared(t), t)
        for t in ["docker run --name mysql mysql:8; mysql -uroot -p%s", "docker exec --name mysql mysql -p%s", "mysql -p%s", "mysql -p3306%s"]:
            self.assertTrue(wiki.secret_problem(t % self.PW.split("&")[0]), t)
        self.assertTrue(wiki.secret_problem("mysql -uroot -p123456"))

    def test_long_lines_take_a_time_in_step_with_their_length(self):
        for unit in [" \\", "\\", " \\\n", " \\ -P", " '", " \"'", " -p", " -u", " -u$A/", ";git -ua/", " ^\n", " `\n", "curl ", " sshpass", " -u ''", " -p\"", "  ",
                     " mysql", " --name mysql", " -u {", " -u $(", " -u <", " -a", "\\\\n"]:
            for command in ("curl", "sshpass", "mysql", "mycli", "mongosh"):
                def took(n):
                    text, best = (command + unit * n)[:n], 9
                    for _ in range(2):
                        started = time.process_time()
                        share.logins(text)
                        for pattern, what in wiki.SECRET_VALUES:
                            if what == "a password for " + command:
                                list(pattern.spans(text))
                        best = min(best, time.process_time() - started)
                    return best
                self.assertLess(took(16000), max(1, 12 * took(4000)), (command, unit))


class TestRecords(unittest.TestCase):
    def test_a_field_with_a_shape_of_its_own_says_nothing_else(self):
        good = {"source": "extract", "evidence": "user", "learned": "2026-12-01T00:00:00Z", "said": "2026-12-01T00:00:00Z",
                "was": "memory.md#" + "a1" * 6, "by": "Kim", "repo": {"slug": "example.com/acme/shop", "commit": "a1" * 20},
                "files": [{"path": "a.py", "sha1": "b2" * 20, "symbols": ["f_x"]}]}
        self.assertEqual(teamgate._screen_record(good, ENV), good)
        bad = dict(dict.fromkeys(("source", "evidence", "learned", "said", "was"), "hunter2"), by="Kim",
                   repo={"slug": "example.com/acme/shop", "commit": "hunter2"}, files=[{"path": "a.py", "sha1": "hunter2"}])
        self.assertEqual(teamgate._screen_record(bad, ENV), {
            "by": "Kim", "repo": {"slug": "example.com/acme/shop"}, "files": [{"path": "a.py", "symbols": []}]})

    def test_a_hash_is_a_whole_one(self):
        half = "a1" * 16  # as long as many services' keys
        got = teamgate._screen_record({"repo": {"commit": half}, "files": [{"path": "a.py", "sha1": half, "symbols": []}]}, ENV)
        self.assertEqual(got, {"repo": {}, "files": [{"path": "a.py", "symbols": []}]})

    def test_a_key_in_a_name_has_no_word_beside_it(self):
        name = "key" + "-" + made("name", 32, HEX_DIGITS)
        got = teamgate._screen_record({"repo": {"name": name, "branch": "fix/" + name, "slug": "example.com/acme/" + name},
                                       "files": [{"path": name + ".txt", "symbols": []}, {"path": "a.py", "symbols": [name]}]}, ENV)
        self.assertEqual(got, {"repo": {}, "files": [{"path": "a.py", "symbols": []}]})

    def test_a_field_over_its_cap_is_dropped_not_cut(self):
        token = TOKENS["npm token"]
        for branch in ("b" * 40 + "-" + token, "fix/hunter2-" + "b" * 70 + "-password"):
            self.assertEqual(len(branch) > 80, True)
            rec = prov.team_record({"source": "extract", "repo": {"name": branch, "branch": branch, "commit": "a1" * 20}}, "Kim" * 40,
                                   "example.com/" + "a" * 160 + "/" + token)
            got = teamfacts._clean_record(rec, "x")
            self.assertEqual(got, {"source": "extract", "by": ("Kim" * 40)[:80], "repo": {"commit": "a1" * 20}})
        e = {"tag": "a1b2c3d4", "text": "a " * 985 + token, "rel": "memory.md", "time": "2026-12-01T00:00:00Z", "by": "Kim"}
        self.assertEqual(teamfacts._forgotten([e]), [dict(e, text=None)])
        got = prov.imported({"repo": {"branch": "b" * 60 + "-" + token}, "files": [{"path": "a" * 180 + "/" + token}],
                             "commands": ["x" * 180 + " " + token]})
        self.assertEqual(got, {"repo": {}})


if __name__ == "__main__":
    unittest.main()
