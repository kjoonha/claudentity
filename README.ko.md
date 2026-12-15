<h1 align="center">claudentity</h1>

<p align="center">
  <a href="README.md">English</a> | <b>한국어</b>
</p>

<p align="center">
  <b>쓸수록 그 일을 더 잘 아는 Claude.</b><br>
  claudentity = Claude + identity
</p>

## 무엇을 하나

Claude 에게 한 번 말하면, 다음 세션들이 그걸 안다.

```
월요일   "테스트 전에 `docker compose up db` 를 먼저 띄워야 해."
목요일   Claude 가 테스트 전에 알아서 DB 를 띄운다.
```

claudentity 는 배운 것을 **아이덴티티 (identity)** 별로 보관한다. 아이덴티티는 `backend`, `docs` 같은 이름으로, 자기 soul (무엇을 위한 것인지) 과 자기 기억을 가진다. 그 아이덴티티로 일하는 세션은 어느 폴더에서든 아이덴티티가 아는 것을 안고 시작한다.

## 설치

```
claude plugin marketplace add kjoonha/claudentity
claude plugin install claudentity@claudentity
```

Claude Code 2.1.322 이상, Python 3.8 이상 (표준 라이브러리만), git 이 필요하다. 백그라운드에서 도는 것도, 따로 띄울 DB 나 서버도 없다.

## 알아서 쌓이는 기억

따로 실행할 것은 없다. 평소처럼 일하면 된다.

- **알아서 배운다.** 세션이 끝나면 짧은 모델 호출 한 번이 다음 세션이 알아야 할 것을 남긴다: 명령, 규칙, 함정, 당신이 고쳐 준 것. 배울 것이 없는 세션이 대부분이고, 그때는 아무것도 쓰지 않는다.
- **세션마다 아이덴티티를 고른다.** 요청을 보고 맞는 아이덴티티를 고르고, 어느 아이덴티티인지 한 줄로 알려 준다.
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
| 틀린 내용 지우기 | `/claudentity:memory forget <내용>`, 또는 옆의 ✕ |
| 어디서 배운 것인지 보기 | `/claudentity:memory why <내용>` |
| 마지막 학습 되돌리기 | `/claudentity:memory undo` |
| 이 폴더는 읽지 않기 | `/claudentity:memory exclude` |
| 잠시 학습 멈추기 | `/claudentity:memory pause`, 다시 켤 때 `resume` |
| 아이덴티티 만들기, 보기, 이름 바꾸기, 지우기 | `/claudentity:identity <무엇을 위한 것인지>`, `list`, `rename <옛 이름> <새 이름>`, `remove <이름>` |
| 언어를 넘어 찾기 (선택) | `claudentity setup embeddings` ([인터넷 없는 곳도](docs/memory.ko.md#내-언어로-찾기-선택-임베딩)) |
| 저장소의 커밋 메시지로 아이덴티티 시작하기 | `claudentity identity import --from-git <repo>` |
| 아이덴티티를 Codex, Cursor 같은 다른 에이전트에 주기 | `claudentity identity export <identity> --agents-md -o AGENTS.md` |

## 효과가 있나?

claudentity 는 OKe 기본 모드의 기억에서 출발했다. 아래 수치는 이름을 바꾸기 전, OKe 의 기본 모드로 잰 것이다. 배우고, 정리하고, 찾는 코드는 OKe 의 멀티 에이전트 모드만 쓰던 부분이 빠진 것 말고는 같다.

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

자세히: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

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

- claudentity 가 남기는 것은 모두 당신 컴퓨터의 `~/.claudentity` 에 있는 평범한 markdown 이다.
- 학습은 당신의 Claude 계정을 쓴다. 세션당 2센트쯤 들고, 하루 $2 에 이르면 그날은 멈춘다.
- 비밀번호, 토큰, 키는 저장하지 않고, 세션이 학습기에 닿기 전에 지운다. 그 밖의 것은 `<private>...</private>` 로 감싸면 claudentity 가 읽지 않는다. 어시스턴트가 그 내용을 되풀이한 곳도 마찬가지다.

## 더 보기

- [동작 방식, 모든 설정, 오프라인 설치](docs/memory.ko.md)
