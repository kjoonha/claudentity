# claudentity 레퍼런스

<a href="reference.md">English</a> | <b>한국어</b>

모든 명령, 벤치마크, claude-mem과의 비교. 짧은 소개는 [README](../README.ko.md), 동작 방식과 모든 설정은 [memory.ko.md](memory.ko.md)에.

## 알아서 쌓이는 기억

따로 실행할 것은 없다. 평소처럼 일하면 된다.

- **알아서 배운다.** 세션이 끝나면 짧은 모델 호출 한 번이 다음 세션이 알아야 할 것을 남긴다: 명령, 규칙, 함정, 당신이 고쳐 준 것. 배울 것이 없는 세션이 대부분이고, 그때는 아무것도 쓰지 않는다.
- **세션마다 아이덴티티를 고른다.** 요청을 보고 맞는 아이덴티티를 고르고, 어느 아이덴티티인지 한 줄로 알려 준다.
- **내 습관은 따라다닌다.** 모든 일에 통하게 고쳐 준 것은 아이덴티티가 없는 세션까지 모든 세션에 간다.
- **내 규칙은 늘 지킨다.** "main 에 바로 push 하지 마" 라고 하면, 그 아이덴티티의 모든 세션이 배운 사실과 따로 보는 규칙이 된다. 규칙이 되는 것은 당신이 한 말뿐이다: 모델이 짐작한 규칙이나 남이 준 묶음의 규칙은 보통 사실로 남는다.
- **기억에는 상한이 없고, 시작은 예산 안에서.** 아이덴티티는 배운 사실을 모두 간직한다. 세션은 규칙과, 이 저장소에서 배운 사실을 먼저, 그다음 최신 것을 안고 시작하고, 나머지는 찾아 쓴다: 첫 프롬프트가 거기 맞는 줄을 불러오고, `/claudentity:memory search` 가 지난 세션의 일지까지 찾는다.
- **새 말이 이기고, 낡은 것은 표시된다.** 줄마다 언제 한 말인지, 어느 파일에 관한 것인지 기록한다. 먼저 한 말이 나중 말을 덮어쓰지 못하고, 그 뒤 파일이 바뀐 줄은 세션이 확인할 때까지 `[verify first]` 가 붙는다.
- **내 언어로 찾기 (선택).** 로컬 다국어 임베딩 모델이 한국어 질문으로 영어 wiki 줄을 찾는다. 없으면 단어로 찾는다. 명령 하나로 설치되고, 인터넷 없는 곳에도 들인다.
- **배운 것이 보인다.** 프롬프트 위 한 줄 (`✦ backend · learned 3 today`) 과 상태 줄의 한 행에 뜬다.

## 다루는 법

| 하고 싶은 것 | 방법 |
|---|---|
| claudentity 가 아는 것 보기 | `/claudentity:memory`, 또는 프롬프트 위 줄 클릭 |
| 아는 것과 지난 세션이 한 일 찾기 | `/claudentity:memory search <단어>` |
| 아이덴티티의 모든 세션이 따를 규칙 정하기 | `/claudentity:memory pin <규칙>` (보기: `/claudentity:memory rules`) |
| 틀린 내용 지우기 | `/claudentity:memory forget <내용>`, 또는 옆의 ✕ (팀 사실이면 먼저 묻는다) |
| 어디서 배운 것인지 보기 | `/claudentity:memory why <내용>` |
| 마지막 학습 한 번 되돌리기 | `/claudentity:memory undo` |
| 이 폴더는 읽지 않기 | `/claudentity:memory exclude` |
| 잠시 학습 멈추기 | `/claudentity:memory pause`, 다시 켤 때 `resume` |
| 아이덴티티 만들기, 보기, 이름 바꾸기, 지우기 | `/claudentity:identity <무엇을 위한 것인지>`, `list`, `rename <옛 이름> <새 이름>`, `remove <이름>` |
| 언어를 넘어 찾기 (선택) | `claudentity setup embeddings` ([인터넷 없는 곳도](memory.ko.md#내-언어로-찾기-선택-임베딩)) |
| 저장소의 커밋 메시지로 아이덴티티 시작하기 | `claudentity identity import --from-git <repo>` |
| 아이덴티티를 Codex, Cursor 같은 다른 에이전트에 주기 | `claudentity identity export <identity> --agents-md -o AGENTS.md` |

## 팀 아이덴티티

팀에 연결한 아이덴티티는 배운 사실을 프로젝트의 git 저장소로 함께 쓴다. 동작 방식, 무엇이 가고 무엇이 남는지: [memory.ko.md](memory.ko.md#팀-아이덴티티). `/claudentity:team` 과 `/claudentity:memory` 가 이 명령을 대신 실행하고, 무언가를 보내거나 연결하거나 나가는 단계마다 먼저 묻는다.

| 하고 싶은 것 | 방법 |
|---|---|
| 아이덴티티로 팀 만들기 | `/claudentity:team create <identity>`: `claudentity team create <identity> --plan` 이 올라갈 수 있는 것과 남는 것을 보여 주고, `team create <identity> --private` (또는 `--public`) `--tags <태그> --rules <태그>` 가 고른 줄을 올리고, 고른 규칙, soul, `.claudentity/team.json` 을 pull request 로 제안한다. `--repo <git URL>` 은 팀을 다른 저장소에 둔다 |
| 프로젝트가 가리키는 팀에 연결하기 | `/claudentity:team join`, 또는 세션이 물을 때 "Join": `claudentity team join` (`--as <이름>`: 여기서는 다른 이름으로. `--into <이름>`: 가진 아이덴티티를 그 팀의 내 개인 메모로. 나갈 때까지 팀의 soul 이 그 아이덴티티의 soul 자리를 대신한다) |
| 이 프로젝트에서 다시 묻지 않게 하기 | `claudentity team decline` |
| 팀에서 나가기 | `claudentity team leave <identity>`. `--keep` 은 팀의 사실과 규칙을 먼저 내 개인 메모로 복사한다. `--into` 로 연결했던 아이덴티티는 원래 soul 을 되찾는다 |
| 지금 동기화하기 | `claudentity team sync [<identity>]` (알아서도 돈다) |
| 연결된 아이덴티티, 마지막 동기화, 제안 보기 (`team create` 의 pull request 도) | `claudentity team status` |
| 이 컴퓨터에 남은 것과 그 이유 보기 | `claudentity team held [<identity>]`, 또는 `/claudentity:memory held`. `team create` 가 남긴 줄은 여기가 아니라 `team create <identity> --plan` 이 보여 준다: create 는 `held.json` 을 쓰지 않는다 |
| 개인 메모의 줄을 팀에 보내기 | `/claudentity:memory share <글>`: `claudentity share "<글>"`, 또는 `--tags <태그> ...` |
| 잊은 사실 되살리기 (팀의 것이든 내 것이든) | `/claudentity:memory restore <글>`: `claudentity restore "<글 또는 태그>"` |
| 팀에 규칙 추가나 삭제 제안하기 | `claudentity rules add "<규칙>" --team`, `rules remove "<조각>" --team`. `--again` 은 pull request 가 닫힌 뒤 한 번 더 제안한다 |
| 팀 아이덴티티의 soul 바꾸기 제안 | `claudentity identity soul <identity> --about "<soul>"` |
| 나를 기다리는 제안 보기 | `/claudentity:memory review` |

팀 명령은 JSON 한 줄을 출력한다. `"error"` 가 있으면 요청한 일을 하지 않은 것이다.

**파일.** 아이덴티티 폴더의 `.team` 이 팀을 가리킨다 (이 파일이 없으면 그 아이덴티티의 어떤 것도 공유되지 않는다). `~/.claudentity/team/` 에는:

- `<identity id>/repo/`: claudentity 만 쓰는 저장소의 bare git 복사본 (`claudentity` 브랜치와 기본 브랜치의 `.claudentity/`). claudentity 가 팀을 위해 git 을 쓰는 곳은 여기뿐이고, 내 checkout 은 건드리지 않는다.
- `<identity id>/wiki/`: 마지막 동기화 때의 팀 사실: `memory.md`, `pages/`, `.meta.json` (출처 기록), `forgotten.json`.
- `<identity id>/status.json` (마지막 동기화와 그 오류), `held.json` (이 컴퓨터에 남은 줄과 이유), `approved.json` (내가 공유하기로 고른 줄의 태그: 검사가 통과시킨다), `proposals.json` (규칙과 soul 제안), `creating.json` (끝나지 않은 `team create`), 그리고 `base.json`, `level.json`, `default.json`, `both.json` (다음 동기화의 출발점).
- `declined.json`: 거절했거나 나간 팀. 다시 묻지 않는다.

`~/.claudentity/offered.json` 은 이 컴퓨터에서 이미 물어본 팀의 목록이다.

## 효과가 있나?

**함정.** 함정이 하나씩 숨은 프로젝트 다섯 개에서 (예: 환경 변수가 있어야 도는 테스트), 기억이 있는 세션 15번과 없는 세션 15번을 돌렸다:

| | 기억 없이 | 기억과 함께 |
|---|---|---|
| 통과한 과제 | 11 / 15 | 15 / 15 |
| 함정에 빠진 횟수 | 7 | 0 |
| 평균 턴 수 | 8.2 | 6.9 |

**공개 벤치마크**, 배포되던 그대로의 기억으로 (sonnet):

| 벤치마크 | 무엇을 묻나 | 결과 |
|---|---|---|
| [MemoryCode](https://arxiv.org/abs/2502.13791) (ACL 2025), 대화 14개 | 여러 세션에 걸쳐 주어지고 바뀌는 멘토의 코딩 규칙 따르기 | 최신 규칙의 **0.99** 를 지킴 (기억 없이 0.00, 대화 전체를 붙여 넣으면 0.99) |
| [Hindsight](https://github.com/vectorize-io/hindsight) 의 메모리 평가 | 맞는 사실을 남기기, 나중 말이 먼저 말을 대체하기 | 22 중 19 보관, 교체 5 / 5, 코딩 세션 8 / 8 |
| LOCOMO, claude-mem 의 검색 평가 | 질문 1,535개마다 답이 되는 대화 턴 찾기 | recall@10 **0.65** (claude-mem 발표치 0.56) |

자세히: [bench/memory/RESULTS.md](../bench/memory/RESULTS.md).

## claudentity 와 claude-mem

둘 다 Claude Code 세션을 넘어 기억한다. 고른 길이 다르다:

| | claudentity | [claude-mem](https://github.com/thedotmack/claude-mem) |
|---|---|---|
| 무엇을 남기나 | 짧은 사실, 당신의 규칙, 절차 page. 아이덴티티별로 | 세션의 도구 사용을 관찰한 기록과 세션 요약. 프로젝트별로 |
| 어떻게 배우나 | 세션 한 토막이 끝나면 모델 호출 한 번. 대부분은 아무것도 쓰지 않는다 | 일하는 동안 관찰 에이전트가 도구 사용을 기록으로 바꾼다 |
| 어디에 있나 | `~/.claudentity` 의 평범한 markdown: 읽고, 고치고, git 에 둘 수 있다 | `~/.claude-mem` 의 SQLite 와 Chroma 벡터 저장소 |
| 무엇이 도나 | 백그라운드 없음: Claude Code 의 hook 만 | 로컬 worker 서비스 (Bun) 와 웹 뷰어 |
| 필요한 것 | Python 3.8+, git | Node.js 20.19+ 또는 22.12+, Bun, uv |
| 세션이 안고 시작하는 것 | 아이덴티티의 규칙, 그다음 이 저장소의 사실과 최신 사실. 예산 안에서 | 지난 관찰 기록의 간추린 목록. 자세한 것은 필요할 때 불러온다 |
| 당신이 정한 규칙 | `rules.md`: 그 아이덴티티의 모든 세션이 본다 | My Rules: 일하는 방식에서 규칙을 제안하고, 승인한 것을 Claude Code 에 넣는다 |
| 검색 | `claudentity recall`: 단어, 그리고 선택으로 로컬 다국어 임베딩 | MCP 검색 도구: SQLite FTS5 와 Chroma |
| 다른 에이전트 | 아이덴티티를 `AGENTS.md` 로 내보내 Codex, Cursor 등에 | Codex 등 여러 에이전트에 설치 |
| 검색 벤치마크 (LOCOMO, claude-mem 의 평가) | recall@10 0.65 | recall@10 0.56 (발표치) |

## 개인정보와 비용

- claudentity 가 남기는 것은 모두 당신 컴퓨터의 `~/.claudentity` 에 있는 평범한 markdown 이다. 예외는 팀에 연결한 아이덴티티다: 그 팀의 프로젝트에서 배운 것은 당신의 git 이름과 함께 팀의 저장소로 간다 ([무엇이 가고 무엇이 남나](memory.ko.md#팀-아이덴티티)).
- 학습은 당신의 Claude 계정을 쓴다. 세션의 한 부분을 읽을 때마다 1~7센트쯤 든다 (긴 작업 세션 6개는 세션당 $0.20~$0.90 이었고, 그 뒤 40%쯤 싸졌다. [bench/memory/RESULTS.md](../bench/memory/RESULTS.md)). `learn.daily_usd` 를 정하지 않으면 하루 상한은 없다.
- claudentity 가 아는 형식의 비밀번호, 토큰, 키는 저장하지 않고, 세션이 학습기에 닿기 전에 지운다. 아는 형식이 아닌 비밀은 알아보지 못한다. 그 밖의 것은 `<private>...</private>` 로 감싸면 claudentity 가 읽지 않는다. 어시스턴트가 그 내용을 되풀이한 곳도 마찬가지다.

