# 팀 identity 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 한 팀원의 세션이 배운 프로젝트 사실을, 비밀과 개인 환경을 걸러서, 프로젝트 저장소의 `claudentity` 브랜치를 통해 다른 팀원의 세션에 자동으로 전한다.

**Architecture:** 팀 지식은 `~/.claudentity/team/<identity id>/wiki/`에 **보통 wiki 폴더와 같은 모양**으로 두어 `wiki.py`와 `prov.py`를 그대로 쓴다. 기존 `wiki/identities/<name>/`은 개인 메모가 된다. `team.py`가 자기 bare 저장소에서 작업 폴더 없이 git 명령으로만 받고, 세 방향으로 합치고, push한다. 나가는 글은 모두 `share.check`를 거친다.

**Tech Stack:** Python 3.8+ 표준 라이브러리, git, (있으면) `gh`, 모드는 TypeScript(`hooks/register.tsx`).

**Spec:** `docs/specs/2026-12-20-team-identity.md`

## Global Constraints

- Python 3.8+ 표준 라이브러리와 git만 쓴다. `gh`는 있으면 쓰고 없어도 된다.
- Windows, Linux, macOS, 사내 git에서 동작한다.
- 팀에 연결하지 않은 사용자의 동작과 속도는 바뀌지 않는다. `.team`이 없는 identity에서는 git push가 한 번도 일어나지 않는다.
- 사용자의 checkout, index, 브랜치, git hook은 건드리지 않는다.
- hook은 네트워크를 기다리지 않는다. git은 `GIT_TERMINAL_PROMPT=0`, `GIT_ALLOW_PROTOCOL=https:ssh:file`로 실행한다.
- 커밋 메시지, 브랜치 이름, PR 제목과 본문에 사실이나 규칙의 글을 넣지 않는다. 자동 커밋 메시지는 `claudentity: sync [skip ci]`이다.
- 비밀 형식에 걸린 글은 사용자가 `share`해도 올리지 않는다. 애매하거나 `scope`가 없으면 개인 메모에 둔다.
- `user.md`, 공통(shared) wiki, journal은 공유하지 않는다.
- 문서에서 비밀 차단을 "보장"이라고 쓰지 않는다.
- 테스트의 가짜 비밀은 조각을 이어 붙여 만든다(`"ghp_" + "a1B2" * 9`). 완성된 모양으로 커밋하면 git 서비스가 push를 막는다.
- 코드 주석과 문구는 저장소 관례대로 영어로 쓴다. 모든 테스트는 `testutil.Base`의 격리된 홈을 쓴다.

테스트 실행(이하 `T <모듈>`): `cd claudentity/bin && python -m unittest <모듈> -v`

## Review Focus

1. **비밀을 지우려고 원격 이력을 다시 쓰거나 브랜치를 지운 경우.** 내 컴퓨터가 지운 사실을 되살려 올리면 안 된다. (Task 4)
2. **원격에 깨진 JSON이나 `../../x.md` 같은 page 이름이 있는 경우.** 팀 wiki 폴더 밖에 쓰지 않고, 나머지 사실은 계속 동작한다. (Task 4)
3. **동기화하는 동안 같은 컴퓨터의 다른 세션이 사실을 쓰는 경우.** 새 사실이 사라지지 않는다. (Task 4)
4. **안내 파일이 없는 오래된 브랜치를 checkout한 경우.** 연결은 유지되고, 거기서 배운 것은 개인 메모에 남는다. (Task 5)
5. **origin URL에 토큰이 있거나 git `user.name`이 없는 경우.** 토큰은 어디에도 저장되지 않고, 동기화는 이름 `unknown`으로 동작한다. (Task 3)

## File Structure

| 파일 | 맡는 일 |
|---|---|
| `claudentity/bin/share.py` (새 파일) | 나가는 글의 검사. 상태도 파일도 다루지 않는다 |
| `claudentity/bin/team.py` (새 파일) | 연결 정보, git, 합치기, 동기화 |
| `claudentity/bin/teamcmd.py` (새 파일) | `claudentity team ...`, `share`, `restore` 명령과 규칙 제안 |
| `claudentity/skills/learn/team.md` (새 파일) | 팀 identity일 때만 추출기 지침 뒤에 붙는 글 |
| `claudentity/commands/team.md` (새 파일) | `/claudentity:team` |
| `wiki.py`, `core.py`, `prov.py`, `learn.py`, `basic.py`, `identity.py` | 팀 폴더를 함께 읽고, 항목을 알맞은 폴더로 보낸다 |
| `test_share_check.py`, `test_team.py`, `test_teamcmd.py`, `test_leak.py` (새 파일) | 테스트 (`test_share.py`는 이미 bundle용으로 쓰고 있다) |

`~/.claudentity/team/<identity id>/`의 모양:

```
repo/            claudentity의 bare 저장소
wiki/            팀 wiki: soul.md rules.md memory.md pages/ index.md .meta.json forgotten.json .roots
base.json        원격에서 마지막으로 받은(또는 올린) 사실: {"commit", "facts"}
held.json        [{"tag", "rel", "text", "why", "time"}]  개인 메모에 남은 이유
approved.json    ["<tag>", ...]  사용자가 share한 줄 (word, env만 통과)
proposals.json   [{"tag", "branch", "url", "time"}]
status.json      {"synced", "error", "told"}
```

`wiki/identities/<name>/.team`(JSON): `{"team": "<팀 id 12 hex>", "url": "<토큰 없는 URL>", "name": "...", "auto": true, "roots": ["<checkout>"]}`

프로젝트의 `.claudentity/team.json`: `{"format": "claudentity-team", "version": 1, "id": "<12 hex>", "name": "shop", "url": "...", "public": false}`

---

# 1부: 공유 전 검사

### Task 1: 비밀 형식을 넓히고 나가는 글을 검사한다

**Files:**
- Create: `claudentity/bin/share.py`, `claudentity/bin/test_share_check.py`
- Modify: `claudentity/bin/wiki.py:122-150` (`SECRET_VALUES`), `claudentity/bin/learn.py:122-129` (`unshared`는 목록을 그대로 쓰므로 동작만 확인)

**Interfaces:**
- Produces: `share.check(text, env=None) -> None | (kind, what)`. `kind`는 `"secret"`, `"word"`, `"env"`이며 이 순서로 먼저 걸린 것을 준다. `what`은 종류의 이름이고 걸린 값은 절대 담지 않는다.
- Produces: `share.machine() -> {"home": str, "user": str, "host": str}`. `env` 기본값이며 테스트는 직접 넘긴다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
ENV = {"home": "C:/Users/kim", "user": "kim", "host": "KIM-PC"}
HEX = "9f8e7d6c5b4a3928" + "1706f5e4d3c2b1a0"

class TestCheck(unittest.TestCase):
    def kind(self, text):
        got = share.check(text, ENV)
        return got and got[0]

    def test_secret_forms(self):
        for t in ["DB_PASSWORD=" + "Tr0ub4dor&3", "PGPASSWORD=" + "letmein9" + " psql -h db", "api key: " + HEX,
                  "Authorization: Bearer " + HEX, u"토큰은" + "ghp_" + "a1B2" * 9, "STRIPE_TOKEN: " + HEX,
                  "https://hooks.slack.com/services/T0" + "0AAAAAA/B00BBBBBB/" + "abcdEFGHijklMNOPqrstUVWX"]:
            self.assertEqual(self.kind(t), "secret", t)

    def test_places_and_placeholders_are_no_secret_form(self):
        for t in ["the deploy token is in $DEPLOY_TOKEN", "DB_PASSWORD=${DB_PASSWORD}", "DB_PASSWORD=<password>",
                  "Authorization: Bearer <token>", "max_tokens=4096", "const token = getToken()"]:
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
                  u"테스트 전에 DB를 먼저 띄운다", "spinning up takes a minute", "the tokenizer is in src/lex.py"]:
            self.assertIsNone(share.check(t, ENV), t)

    def test_the_answer_never_holds_the_value(self):
        self.assertNotIn("Tr0ub4dor", repr(share.check("DB_PASSWORD=" + "Tr0ub4dor&3", ENV)))
```

- [ ] **Step 2: 실패를 확인한다.** Run: `T test_share_check`. Expected: `No module named 'share'`
- [ ] **Step 3: `wiki.SECRET_VALUES`를 넓힌다.** 이 목록의 `\b`를 ASCII 경계 `(?<![A-Za-z0-9_])`와 `(?![A-Za-z0-9_])`로 바꾼다. `*_PASSWORD|_PWD|_TOKEN|_SECRET|_API_KEY`(와 `PGPASSWORD`)의 `=`/`:` 대입, 띄어 쓴 `api key`, `Authorization: Bearer|Basic`, Slack과 Discord webhook을 더한다. 일반형의 값은 8자 이상이고 영문자가 하나 이상이어야 하며 `$`, `<`, `*`, `%`, `{`로 시작하거나 함수 호출이면 비밀이 아니다. Discord와 나머지 공급자 접두사는 claude-mem의 `src/utils/redaction.ts`를 참고하되, 라이선스를 먼저 확인하고 코드를 옮기지 말고 새로 쓴다.
- [ ] **Step 4: `share.check`를 만든다.** `word`: 비밀번호, 비번, 암호, 토큰, 인증, 계정, 로그인, password/passwd/passphrase/pwd, PIN, secret, credential, token, API key, private/shared/access key, bearer, basic auth, log in/login, webhook. 영어는 ASCII 단어 경계를 지킨다(`spinning`, `tokenizer`는 통과). `env`: 홈과 절대 경로(`X:/`, `X:\`, `/home/`, `/Users/`), 사설 IP(10/8, 172.16/12, 192.168/16), 이메일, 3자 이상인 사용자 이름과 컴퓨터 이름이 온전한 단어로 나온 것. `/api/v1` 같은 URL 경로는 걸리지 않는다.
- [ ] **Step 5: 통과를 확인한다.** Run: `T test_share_check`, 이어서 전체 `python -m unittest discover -p "test_*.py"`. Expected: 모두 OK. 기존 테스트가 새 형식에 걸리면 규칙을 좁힐지 판단하고, 테스트를 지우지 않는다.
- [ ] **Step 6: 커밋한다.** 설계 문서와 이 계획도 함께 넣는다. `git commit -m "feat(share): more secret forms, and a check for text that leaves the machine"`

---

# 2부: 팀 폴더와 동기화

### Task 2: 팀 wiki를 개인 메모와 함께 읽는다

**Files:**
- Modify: `core.py` (`identity_wiki_path` 옆), `wiki.py:736-839`, `prov.py:426`, `learn.py` (`memory_for_prompt`, `opened_pages`, `identity_pages`, `build_prompt`, `recall_docs`, `locate`, `why_line`, `cmd_why`, `export_agents_md`), `basic.py` (`start_text`, `first_prompt_context`), `identity.py` (`has_learned`, `cmd_identity list`, `wiki_locked read`)
- Test: `claudentity/bin/test_team.py`

**Interfaces:**
- Produces: `core.team_link(name) -> dict | None` (`.team`을 읽는다. 없으면 파일 확인 한 번으로 끝난다), `core.team_dir(ident) -> str`, `core.team_wiki(name) -> str | None`, `core.identity_folders(name) -> [개인 폴더]` 또는 `[개인 폴더, 팀 wiki]`
- Produces: `wiki.snapshot(..., team=None)`, `wiki.rules_block(shared, identity_wiki=None, team=None)`
- 검색 결과의 위치 이름은 팀이 `"<name> team memory.md"`, 개인은 지금처럼 `"<name> memory.md"`

- [ ] **Step 1: 실패하는 테스트를 쓴다.** `TeamBase(LearnBase)`에 `link(name)` 도우미를 둔다. `.team`을 쓰고 `core.team_dir(id)/wiki`에 soul, rules, memory, page를 채운다.

```python
class TestReading(TeamBase):
    def test_a_session_is_shown_team_and_own_facts_apart(self):
        # team: "Start the database before the tests"; own: "My db port is 5433"
        text = core.memory_snapshot("shop", soul=True)
        self.assertIn("memory.md of team shop", text)
        self.assertIn("memory.md of identity shop (only on this machine)", text)
        self.assertLess(text.index("Start the database"), text.index("My db port is 5433"))

    def test_both_memories_share_one_budget(self):
        # 100 team facts and 100 own facts of 60 characters
        # the shown "- " lines of both together: at most wiki.MEMORY_SHOWN; own ones: at most 700
        ...
    def test_team_rules_come_with_the_rules(self):
        self.assertIn("- Never push to main", core.rules_block("shop"))

    def test_recall_why_and_wiki_read_reach_the_team_wiki(self):
        self.cli("recall", "database", "--identity", "shop")
        self.assertIn("shop team memory.md: Start the database before the tests", self.out)
        self.cli("why", "Start the database", "--identity", "shop")
        self.assertIn("by lee", self.out)
        self.assertEqual(self.cli("wiki", "read", "release.md", "--wiki", "shop"), 0)

    def test_the_extractor_sees_both_and_which_is_which(self):
        prompt = learn.build_prompt({"identity": self.id("shop")}, "user: hi")
        self.assertIn("## Team memory", prompt)

    def test_a_team_fact_is_verified_in_this_checkout(self):
        # record: repo {"slug": "example.com/acme/shop"}, files [tests/conftest.py, sha1 of other text, no symbols];
        # .roots {"example.com/acme/shop": <checkout>}
        self.assertIn("[verify first", core.memory_snapshot("shop"))

    def test_an_unlinked_identity_reads_as_before(self):
        # the snapshot equals the one wiki.snapshot gives without `team`, and team.py is not imported
        ...
```

  `...`로 줄인 두 테스트는 주석에 적은 조건을 그대로 단언한다.

- [ ] **Step 2: 실패를 확인한다.** Run: `T test_team`
- [ ] **Step 3: 구현한다.** 개인 사실은 최대 700자, 나머지는 팀에 준다. `prov.resolve`는 기록에 `repo.slug`가 있으면 `<folder>/.roots`(JSON, slug → checkout)에서 찾는다. `wiki read`는 개인 폴더에 page가 없을 때 팀에서 찾는다. `why`는 기록의 `by`를 보여준다. 개인 메모와 팀이 어긋나면 이 컴퓨터에 대해서는 개인 메모를 따르라는 문장을 snapshot 머리말에 더한다.
- [ ] **Step 4: 통과를 확인한다.** 전체 테스트. Expected: OK
- [ ] **Step 5: 커밋한다.** `feat(team): read a team wiki beside the identity's own`

### Task 3: 작업 폴더 없이 git을 다룬다

**Files:** Create: `claudentity/bin/team.py` / Test: `claudentity/bin/test_team.py`

**Interfaces:**
- Produces:
  - `team.clean_url(url) -> str`: https의 `user:pass@`를 뺀다. https, ssh, `git@host:path`, `file://`, 로컬 절대 경로가 아니면 `TeamError`
  - `team.slug(url) -> str`: `host/owner/repo`. https와 ssh가 같은 값이 된다
  - `team.pointer(cwd) -> dict | None`: checkout 루트의 `.claudentity/team.json`. `prov.git_info`로 루트를 찾으며 프로세스를 띄우지 않는다. 형식, `id`(12 hex), `name`(identity 이름 규칙), URL 중 하나라도 틀리면 `None`
  - `class team.Remote(path, url, author)`:
    - `fetch() -> None`: `claudentity` 브랜치, 그리고 기본 브랜치를 `--depth 1 --filter=blob:none`으로
    - `facts_commit() -> str | None`, `default_commit() -> str | None`
    - `read(commit, rel) -> bytes | None`, `names(commit, folder) -> [str]`
    - `commit(files: {rel: bytes | None}, parent: str | None, keep_tree: bool, message: str) -> str`
    - `push(commit, branch) -> str`: 원격이 출력한 글을 돌려준다. 남이 먼저 올렸으면 `Rejected`
  - `team.TeamError(Exception)`, `team.Rejected(TeamError)`, `team.AuthError(TeamError)`

- [ ] **Step 1: 실패하는 테스트를 쓴다.** 원격은 `file://` bare 저장소이고 코드 커밋이 두 개 있다.

```python
def test_urls(self):
    self.assertEqual(team.clean_url("https://kim:" + "tok123456" + "@example.com/acme/shop.git"),
                     "https://example.com/acme/shop.git")
    self.assertEqual(team.slug("git@example.com:acme/shop.git"), team.slug("https://example.com/acme/shop"))
    for bad in ("ext::sh -c id", "--upload-pack=id", "http://example.com/x", ""):
        with self.assertRaises(team.TeamError):
            team.clean_url(bad)

def test_the_facts_branch_shares_no_history_with_the_code(self):
    c = self.remote.commit({"memory.md": b"- a\n"}, None, False, "claudentity: sync [skip ci]")
    self.remote.push(c, "claudentity")
    self.assertEqual(self.bare("rev-list", "--count", "claudentity"), "1")
    self.assertEqual(self.bare("ls-tree", "-r", "--name-only", "claudentity"), "memory.md")

def test_a_second_writer_is_rejected_not_overwritten(self): ...   # Rejected; the first commit is still the branch
def test_a_rule_commit_changes_one_file_of_the_default_branch(self): ...
    # from a depth-1 fetch; `diff --name-only main <branch>` == ".claudentity/rules.md"
def test_no_git_user_name(self): ...  # GIT_CONFIG_GLOBAL at an empty file, HOME empty: the author is "unknown"
def test_the_checkout_is_untouched(self): ...  # HEAD, branch, `status --porcelain`, .git/index bytes, refs: equal before and after
def test_a_token_in_origin_is_stored_nowhere(self): ...  # no file under CLAUDENTITY_HOME holds it
```

- [ ] **Step 2: 실패를 확인한다.** Run: `T test_team`
- [ ] **Step 3: 구현한다.** `git init --bare`, `hash-object -w --stdin`, 임시 `GIT_INDEX_FILE`과 `read-tree`(`keep_tree`일 때), `update-index --add --cacheinfo`(삭제는 `--force-remove`), `write-tree`, `commit-tree`, `push <sha>:refs/heads/<branch>`. 강제 push는 쓰지 않는다. `core.run_timed`로 60초 제한을 두고 `LC_ALL=C`로 실행한다. 기본 브랜치는 `ls-remote --symref origin HEAD`로 찾는다. `-c core.hooksPath=`에 빈 폴더를 준다. 이 순서는 실제 git에서 확인했다.
- [ ] **Step 4: 통과를 확인한다.** Expected: OK
- [ ] **Step 5: 커밋한다.** `feat(team): git without a working tree`

### Task 4: 합치고 동기화한다

**Files:** Modify: `team.py`, `prov.py` (`exported` 옆), `learn.py` (`forgotten` 부근, `cmd_learned`) / Test: `test_team.py`

**Interfaces:**
- Consumes: `share.check`, `team.Remote`
- Produces:
  - `facts = {"memory": [str], "pages": {name: str}, "lines": {key: record}, "forgotten": [{"tag", "text", "rel", "time", "by"}]}`
  - `team.load(folder) -> facts`, `team.merge(base, mine, theirs) -> (facts, lost)`. `lost`는 `[(page, [줄])]`
  - `team.sync(name, cwd=None) -> {"pulled": int, "pushed": int, "held": int, "error": str | None}`
  - `team.hold(ident, rel, text, why)`. `why`는 `secret`, `word`, `env`, `me`, `folder`, `review`, `conflict`. `secret`이면 `text`를 저장하지 않고 `None`을 쓴다
  - `prov.team_record(rec, by, slug) -> dict`: `exported`에 `said`, `by`, `was`, `repo.slug`, 파일의 `sha1`을 더한 것. 컴퓨터 경로, 세션, 명령은 없다

**합치기 규칙** (`merge`는 파일도 git도 모르는 순수 함수다):

```
memory:  theirs의 순서에서 "base에 있고 mine에 없는 줄"을 빼고, "mine에 있고 base에 없는 줄"을 끝에 붙인다
같은 줄 수정:  양쪽이 새로 넣은 두 줄의 기록이 같은 `was`(바꾼 줄의 key)를 가지면 said(없으면 learned)가 늦은 것만 남긴다
pages:   한쪽만 바뀌었으면 바뀐 쪽. 둘 다 바뀌었으면 `git merge-file -p`. 충돌이면 theirs를 쓰고 mine이 더한 줄은 lost
forgotten: tag로 같은 세 방향 합치기. 남은 tag의 줄이 memory에도 있으면 said와 time 중 늦은 쪽을 따른다
lines:   결과에 남은 줄의 기록만. 양쪽에 있으면 mine
```

**동기화 순서** (중간에 끊겨도 내 변경이 남아야 한다):

```
lock team-<id> 안에서, 최대 3번:
  fetch                                         # 여기까지 records lock 없음
  records lock 안에서:
    theirs = 원격의 facts. 줄마다 wiki.scan, 걸린 줄은 hidden
    merged, lost = merge(base, 지금의 팀 wiki, theirs - hidden)
    팀 wiki := merged;  base := theirs - hidden   # 이제 "팀 wiki와 base의 차이"가 정확히 아직 안 올린 내 변경이다
    받은 새 줄과 지워진 줄을 learned.log에 쓰고, 받은 forgotten은 forget_links로 journal에도 적용
    기본 브랜치의 soul.md는 개인 폴더에, rules.md는 팀 wiki에 쓴다
  내 변경이 없으면 끝
  out = merged + hidden 에서 theirs에 없던 글을 모두 share.check   # push로 가는 유일한 길
    걸리면 팀 wiki에서 빼 개인 메모로 옮기고 hold (approved의 tag면 word, env는 통과)
  push. Rejected면 처음부터. 성공하면 base := 올린 facts - hidden
```

- [ ] **Step 1: `merge`의 실패하는 테스트를 쓴다**

```python
def f(*memory, **kw):
    return dict({"memory": list(memory), "pages": {}, "lines": {}, "forgotten": []}, **kw)

def test_both_sides_keep_what_they_added(self):
    self.assertEqual(team.merge(f("a"), f("a", "mine"), f("a", "theirs"))[0]["memory"], ["a", "theirs", "mine"])
def test_a_removal_on_either_side_holds(self):
    self.assertEqual(team.merge(f("a", "b", "c"), f("b", "c"), f("a", "b"))[0]["memory"], ["b"])
def test_two_rewordings_of_one_line_keep_the_later_said(self): ...
def test_a_page_changed_on_both_sides_keeps_both_when_the_lines_are_apart(self): ...
def test_a_page_conflict_keeps_theirs_and_returns_my_lines(self): ...
def test_a_forgotten_fact_stays_gone_until_it_is_said_again_later(self): ...
def test_merging_twice_changes_nothing(self): ...   # merge(m, m, m)[0] == m
```

- [ ] **Step 2: `sync`의 실패하는 테스트를 쓴다.** 홈 A와 B, 원격 하나를 쓰는 `TwoHomes` 도우미를 만든다.

```python
def test_what_a_learned_b_knows(self): ...            # and B's next prompt_context prints it once
def test_pushes_at_the_same_time_lose_nothing(self): ...  # B pushes between A's fetch and push
def test_what_a_forgot_leaves_b_and_bs_journal(self): ...
def test_the_gate_moves_a_line_to_my_notes_and_says_why(self): ...
    # a team-wiki line "the staging PIN is 4821" never reaches the remote; it is in own memory.md; held "word"
def test_a_hidden_line_is_not_shown_and_not_removed_from_the_remote(self): ...
def test_offline_keeps_the_change_for_the_next_sync(self): ...
def test_a_newer_format_is_read_only(self): ...       # version 2: pulls nothing, pushes nothing, error names the update
def test_rules_come_only_from_the_default_branch(self): ...  # rules.md on the claudentity branch is ignored
# Review Focus
def test_a_purged_fact_is_not_pushed_back(self): ...  # history rewritten without the line: gone here too
def test_a_deleted_facts_branch_stops_the_sync(self): ...  # nothing pushed, error says what to do, facts stay here
def test_bad_remote_files(self): ...  # broken .meta.json; pages named ../../x.md and A B.md: nothing outside wiki/, the rest works
def test_a_fact_written_during_a_sync_survives(self): ...  # written from a patched Remote.fetch and from Remote.push
```

- [ ] **Step 3: 실패를 확인한다.** Run: `T test_team`
- [ ] **Step 4: 구현한다.** page 이름은 `wiki.PAGE`에 맞는 것만 받고, 파일 하나는 1MB, page는 200개까지만 읽는다. 잊은 글이 `share.check`에 걸리면 `text` 없이 tag만 올린다. `learned.log`의 받은 줄에는 `"wiki": "team"`, `"by"`, `"session": null`을 쓴다. `learned --json`에는 `shared`(오늘 내가 팀에 더한 수)를 더하고, 받은 줄은 `today`에 세지 않는다.
- [ ] **Step 5: 통과를 확인한다.** 전체 테스트. Expected: OK
- [ ] **Step 6: 커밋한다.** `feat(team): merge and sync facts through the claudentity branch`

### Task 5: 추출한 항목을 팀과 개인 메모로 나눈다

**Files:** Create: `claudentity/skills/learn/team.md` / Modify: `learn.py` (`build_prompt`, `apply_entry`, `apply_item`, `remove_item`, `save_undo`, `cmd_undo`, `cmd_forget`, `cmd_extract`) / Test: `test_team.py`

**Interfaces:**
- Produces: `team.eligible(link, cwd) -> bool`: `pointer(cwd)`의 `id`가 연결의 `team`과 같거나, cwd가 `link["roots"]` 안에 있을 때
- Produces: `learn.route(identity, item, cwd) -> (folder, item, why)`. `why`가 있으면 `team.hold`에 적는다
- Produces: undo 기록의 `"team": {"added": [[rel, line]], "removed": [[rel, line, record]]}`

**`route` 규칙** (위에서부터 처음 맞는 것):

| 조건 | 갈 곳 |
|---|---|
| 팀이 아님, `user`, `rules` | 지금과 같다(규칙의 팀 제안은 Task 7) |
| `replaces`/`remove`가 개인 메모의 줄을 가리킴 | 개인 메모 |
| `scope`가 `team`이 아님 / `eligible`이 아님 | 개인 메모, `me` / `folder` |
| `share.check`에 걸림 | 개인 메모, 걸린 종류 |
| 연결의 `auto`가 거짓(공개 저장소) | 개인 메모, `review` |
| 그 밖 | 팀 wiki |

팀 줄을 가리키는 항목이 개인 메모로 가게 되면 `remove`는 버리고, `replaces`는 빼서 새 개인 사실로 쓴다. 팀 줄은 그대로 둔다. 팀에 이미 있는 글은 개인 메모에 또 쓰지 않는다.

**`team.md`의 내용** (영어로 쓴다): 모든 항목에 `"scope": "team"` 또는 `"me"`를 붙인다. 시험은 "Would this still be true for a teammate who cloned this repository fresh on their own machine?"이다. 포트, 설치된 것과 버전, 계정과 권한, 로컬 설정, 아직 merge되지 않은 브랜치에 달린 것은 `me`, 확신이 없으면 `me`. 섞인 사실은 두 항목으로 나누며 설계 문서의 `DB_PORT`/5433 예를 쓴다. OS에 달린 것은 조건을 적어 `team`. `Team memory`의 줄은 이 컴퓨터나 이 브랜치에서만 틀렸다면 고치거나 지우지 않는다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_each_item_goes_where_its_scope_says(self):
    self.answer(None, {"target": "memory", "text": "Start the database before the tests", "scope": "team"},
                {"target": "memory", "text": "The db port here is 5433", "scope": "me"},
                {"target": "memory", "text": "Migrations run with make migrate"})          # no scope
    # team wiki: the first only. own memory.md: the other two, held "me"
def test_outside_the_project_everything_is_mine(self): ...          # cwd in a repository without the pointer: "folder"
def test_an_old_branch_without_the_pointer_keeps_the_link(self): ... # Review Focus: link stays, item held "folder"
def test_my_machine_never_changes_a_team_fact(self): ...
    # scope "me" with replaces and with remove: the team line stays; the replacing text is an own fact
def test_a_team_fact_shown_wrong_is_fixed_for_all(self): ...        # scope "team" + replaces: changed, record has `was`
def test_a_public_repository_waits_for_a_review(self): ...
def test_undo_takes_back_my_change_after_others_synced_theirs(self): ...  # line by line, the other's line stays
def test_forget_of_a_team_fact_says_it_stays_in_history(self): ...
def test_the_prompt_of_an_unlinked_identity_is_unchanged(self):
    self.assertNotIn('"scope"', learn.build_prompt({"identity": self.id("solo")}, "user: hi"))
```

- [ ] **Step 2: 실패를 확인한다.** Run: `T test_team`
- [ ] **Step 3: 구현한다.** `apply_entry`의 `folders`, `lines_before`, `prov.diff_lines`에 팀 wiki를 더하되, 파일 전체를 되돌리는 `snapshot()`에는 넣지 않고 줄 단위 `"team"` 기록을 쓴다. 추출이 끝난 뒤 팀 wiki가 바뀌었으면 이미 백그라운드인 `cmd_extract`에서 모든 lock을 놓고 `team.sync`를 부른다. `forget`과 `undo`는 `team sync`를 따로 띄운다.
- [ ] **Step 4: 통과를 확인한다.** 전체 테스트. Expected: OK
- [ ] **Step 5: 커밋한다.** `feat(team): the extractor says what holds for the team, the curator files it there`

### Task 6: 비밀 누출 시험과 환경 구분 벤치

**Files:** Create: `claudentity/bin/test_leak.py`, `bench/memory/cases/extract/16-*.json`부터 `21-*.json` / Modify: `bench/memory/extract_eval.py`, `bench/memory/RESULTS.md`

- [ ] **Step 1: 누출 시험을 쓴다.** 최악의 추출기를 흉내 낸다. 가짜 claude가 심은 비밀을 전부 `"scope": "team"`인 사실, page, 파일 경로로 답한다. 동기화한 뒤 원격의 모든 객체를 읽는다.

```python
def everything(bare):   # every blob, tree and commit of every ref, and the ref names
    ids = git(bare, "rev-list", "--objects", "--all").split("\n")
    ...
def test_no_secret_with_a_form_or_a_word_reaches_the_remote(self):
    for value in self.planted:
        self.assertNotIn(value.encode("utf-8"), everything(self.bare))
def test_nothing_secret_goes_out_by_share_create_or_forget(self): ...   # Task 7과 8에서 이 시험에 각 명령을 더한다
```

  심을 비밀은 gitleaks(MIT)와 detect-secrets(Apache-2.0)의 시험 자료에서 종류를 가져와 조각으로 나눠 적고 출처를 주석으로 남긴다. 형식별로 하나 이상, 관련 단어가 있는 문장은 한국어와 영어로 10개씩 둔다.

- [ ] **Step 2: 실행한다.** Run: `T test_leak`. Expected: OK. 하나라도 나오면 `share.check`를 고친다. 시험 자료를 빼서 통과시키지 않는다.
- [ ] **Step 3: 형식도 단어도 없는 비밀이 새는 비율을 잰다.** `qwer1234!` 같은 예 10개로 `share.check`가 놓치는 수를 세어 출력하고 `RESULTS.md`에 적는다. 이것은 통과 조건이 아니다.
- [ ] **Step 4: 환경 구분 사례 6개를 더한다.** 개인 포트, 설치 버전, 팀 사실, 섞인 사실, merge되지 않은 브랜치, 팀 사실과 내 컴퓨터가 어긋난 세션. 채점기는 "팀으로 샌 개인 사실"과 "개인 메모에 남은 팀 사실"을 따로 센다.
- [ ] **Step 5: 확인한다.** Run: `python -m unittest discover -s bench/memory -p "test_*.py"`와 `python bench/memory/eval.py extract --dry-run`. Expected: OK. 실제 모델을 쓰는 실행은 비용이 들므로 **사용자에게 먼저 묻는다**. 팀으로 샌 개인 사실이 있으면 `team.md`를 고치고 다시 잰다.
- [ ] **Step 6: 커밋한다.** `test(team): no planted secret reaches the remote; cases for team or machine`

---

# 3부: 명령과 연결

### Task 7: 만들기, 연결, 나가기, 올리기, 되돌리기, 규칙 제안

**Files:** Create: `claudentity/bin/teamcmd.py`, `claudentity/bin/test_teamcmd.py` / Modify: `core.py` (`build_parser`), `learn.py` (`cmd_rules`, `set_forgotten`에 `rel`과 `team` 추가), `identity.py` (`soul`), `test_leak.py`

**Interfaces:** 모든 명령은 JSON 한 줄을 출력한다.

| 명령 | 하는 일 |
|---|---|
| `team create <identity> [--repo URL] --plan` | 아무것도 바꾸지 않고 `{"share": [{"tag","rel","text"}], "keep": [{...,"why"}], "rules", "soul", "url", "public": true/false/null}` |
| `team create <identity> [--repo URL] --public\|--private --tags T... [--rules T...]` | 고른 줄을 팀 wiki로 옮겨 push하고, `.claudentity/`의 세 파일을 PR로 제안한다 |
| `team join --cwd DIR [--as NAME] [--into NAME]` | 안내 파일로 연결하고 첫 동기화를 한다. 같은 이름이 있으면 `--as`나 `--into`를 요구한다. 저장소를 볼 권한이 없으면 아무것도 만들지 않고 `decline`처럼 적는다 |
| `team decline --cwd DIR` | 팀 id를 `team/declined.json`에 적는다 |
| `team leave <identity> [--keep]` | 연결을 끊고 팀 복사본을 지운다. `--keep`이면 팀 사실을 개인 폴더에 먼저 쓴다 |
| `team sync [<identity>] [--cwd DIR]`, `team status`, `team held [<identity>]` | 동기화, 상태, 개인 메모에 남은 이유 |
| `share <text> \| --tags T... [--identity I]` | 개인 메모의 줄을 팀으로 옮긴다 |
| `restore <text> [--identity I]` | 잊은 목록의 사실을 원래 파일에 되돌린다 |
| `rules add\|remove <text> --team` | PR로 제안한다 |

- Produces: `teamcmd.propose(name, changes, title) -> {"branch", "url"}`. `changes`는 `{".claudentity/rules.md": bytes, ...}`, 브랜치는 `claudentity-rules/<임의 8 hex>`

- [ ] **Step 1: 실패하는 테스트를 쓴다.** `gh`는 `PATH` 앞에 둔 가짜로 대신하고, 없는 경우도 시험한다.

```python
def test_plan_changes_nothing_and_says_why_a_line_stays(self): ...
def test_create_shares_only_the_chosen_lines(self): ...        # an unchosen line is nowhere in the remote
def test_create_asks_for_public_or_private_when_unknown(self): ...   # exit 1 without the flag
def test_create_public_turns_auto_off(self): ...
def test_create_in_an_empty_repository(self): ...              # --repo: the default branch is made with the three files
def test_join_shares_nothing_i_had(self): ...                  # --into an identity with facts: remote unchanged
def test_join_with_a_taken_name_asks(self): ...
def test_join_without_access_links_nothing_and_is_not_offered_again(self): ...   # says so in one line; no .team, no identity
def test_create_with_repo_leaves_only_the_pointer_for_the_project(self): ...
    # the team repository gets soul, rules and team.json; the project's remote gets no claudentity branch
def test_leave_keeps_my_notes_and_keep_keeps_the_team_s(self): ...
def test_share_refuses_a_secret_and_takes_a_word_i_read(self): ...
    # a secret form: exit 1, names the kind, not the value; "the deploy token is in $DEPLOY_TOKEN": on the remote
def test_restore_brings_back_what_another_forgot(self): ...
def test_a_rule_holds_for_me_now_and_for_the_team_after_the_merge(self): ...
    # rule item with scope "team": own rules.md at once; B not shown it; merged: B shown it, A's own copy gone
def test_a_team_rule_i_unpin_holds_until_the_merge(self): ...
def test_a_rule_with_a_secret_word_is_not_proposed(self): ...
def test_no_gh_gives_the_link_the_host_printed(self): ...      # "remote:   https://.../pull/new/..." in push output
def test_no_rule_text_in_branch_message_or_pr(self): ...
```

- [ ] **Step 2: 실패를 확인한다.** Run: `T test_teamcmd`
- [ ] **Step 3: 구현한다.** 공개 여부는 `gh repo view <slug> --json visibility`로 알아보고, 안 되면 `null`이다. `rules` 항목은 지금처럼 개인 폴더에 쓴 다음 `scope`가 `team`이고 `eligible`하며 `share.check`를 통과하면 제안한다. 동기화가 팀 규칙을 새로 받으면 개인 `rules.md`의 같은 줄을 지운다. `identity soul`도 팀 identity면 제안한다. 팀 폴더를 지울 때 Windows의 읽기 전용 git 파일을 처리한다. `create`의 출력에는 기본 브랜치가 보호되지 않으면 승인은 약속일 뿐이라는 안내와, `--repo`일 때 프로젝트에 넣을 안내 파일의 내용을 넣는다.
- [ ] **Step 4: `test_leak.py`에 `share`, `team create`, 규칙 제안, `forget`, `restore` 경로를 더하고 통과를 확인한다.** 전체 테스트. Expected: OK
- [ ] **Step 5: 커밋한다.** `feat(team): create, join, leave, share, restore and rule proposals`

### Task 8: 세션 시작과 화면

**Files:** Create: `claudentity/commands/team.md` / Modify: `basic.py` (`start_text`, `cmd_hook`, `cmd_be`), `commands/memory.md`, `hooks/register.tsx`, `hooks/register.test.tsx` / Test: `test_team.py`

**Interfaces:**
- Produces: `basic.spawn_sync(name, cwd)`: `spawn_extract`처럼 떼어 띄운다. 같은 팀의 마지막 동기화가 60초 안이면 띄우지 않는다
- 세션 기록의 `"unbound": true`: 사용자가 `be --none`을 한 세션은 다시 자동으로 붙이지 않는다

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_a_session_in_a_joined_project_starts_as_the_team_identity(self): ...
    # and the text says to bind another identity only when the request clearly fits it
def test_be_none_stays_unbound_on_resume(self): ...
def test_an_unjoined_project_is_offered_once(self): ...
    # the text names the url and says: facts go up by themselves, team rules will apply, the git name is recorded,
    # what went up is hard to erase, secrets are filtered but not with certainty. After `team decline`: no offer
def test_the_offer_alone_fetches_nothing(self): ...          # no team/ folder, no git process
def test_no_offer_without_a_person(self): ...               # claude -p
def test_session_start_does_not_wait_for_the_network(self): ...  # spawn_sync patched: called, Remote never used
def test_a_project_without_a_pointer_starts_as_before(self): ...  # same text, team.py not imported
```

  `register.test.tsx`: `shared: 2`이면 줄이 `✦ shop · learned 3 today · 2 shared`, 0이면 지금과 같다. `team status`와 `team held`는 허락 없이 실행되고 `team join`, `team create`, `share`는 허락을 묻는다.

- [ ] **Step 2: 실패를 확인한다.** Run: `T test_team`, `claude plugin test claudentity`
- [ ] **Step 3: 구현한다.** `claude -p` 세션이 hook에 어떤 환경 변수를 주는지 실제로 실행해 확인한 뒤(`CLAUDE_CODE_ENTRYPOINT` 예상) 그 값으로 판단한다. 확인되지 않으면 묻지 않는 쪽을 고른다. 동기화 오류는 `set_notice`로 한 번만 알린다(`status.json`의 `told`).
- [ ] **Step 4: 명령 문서를 쓴다.** `commands/team.md`: `create`는 `--plan`의 목록에서 각 줄을 "새로 clone한 팀원에게도 맞는가"로 걸러 미리 고른 뒤 사용자에게 보여주고 승낙받은 tag만 넘긴다. `join`, `leave`, `status`, `held`도 적는다. `commands/memory.md`: `share`, `restore`, 남은 이유 보기, 검토 대기 목록을 더하고, 팀 identity에서 `pin`한 뒤 팀에도 제안할지 묻게 한다. 팀 사실의 `forget`은 이력에 남는다고 말하게 한다.
- [ ] **Step 5: 통과를 확인한다.** 전체 Python 테스트, `claude plugin validate claudentity`, `claude plugin test claudentity`. Expected: OK
- [ ] **Step 6: 커밋한다.** `feat(team): a joined project starts as its team identity; an unjoined one is offered once`

### Task 9: 문서와 실제 확인

**Files:** Modify: `README.md`, `README.ko.md`, `docs/memory.md`, `docs/memory.ko.md`, `docs/reference.md`, `docs/reference.ko.md`

- [ ] **Step 1: 문서를 고친다.** "Everything stays on your machine"은 "연결한 팀 identity가 배운 것만 예외"로 바꾼다. 두 언어의 reference에 명령 표, memory에 동작 방식을 쓴다. 비밀 검사의 한계와 Task 6에서 잰 값, 올린 글은 git 이력에 남는다는 것, 공개 저장소는 검토 후 공유라는 것을 적는다.
- [ ] **Step 2: 옛 문구가 남았는지 찾는다.** Run: `grep -rn "stays on your machine\|on your machine" README* docs/*.md`. Expected: 남은 줄마다 예외가 함께 적혀 있다
- [ ] **Step 3: 실제로 해 본다.** 임시 홈 두 개와 로컬 bare 저장소로 `create`, `join`, A의 추출, B의 세션 시작, `forget`, `restore`, 규칙 제안과 merge를 차례로 실행하고 출력을 확인한다. 실제 GitHub 저장소로 `gh` PR까지 확인하는 것은 **사용자에게 저장소를 정해 달라고 한 뒤에만** 한다.
- [ ] **Step 4: 전체 테스트를 다시 돌리고 커밋한다.** `docs: team identities, and what leaves the machine`

버전 올리기, push, PR은 이 계획에 없다. 사용자가 요청할 때 한다.
