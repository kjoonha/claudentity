<p align="center">
  <img src="docs/assets/logo.svg" alt="claudentity" width="120">
</p>

<h1 align="center">claudentity</h1>

<p align="center">
  <b>내 Claude 에게 아이덴티티를.</b><br>
  <sub>claudentity = Claude + identity</sub>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/claudentity/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/claudentity/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Fclaudentity%2Fmain%2Fclaudentity%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=6b55d6" alt="version">
  <a href="https://github.com/kjoonha/claudentity/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/claudentity?style=flat&logo=github" alt="GitHub stars"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/storage-plain%20markdown-2ea44f" alt="Storage: plain markdown">
</p>

<p align="center">
  <a href="README.md">English</a> | <b>한국어</b>
</p>

<p align="center">
  <img src="docs/assets/hero.svg" alt="새 세션 둘이 테스트를 돌린다: 기억이 없으면 실패하고 또 설명해야 하고, claudentity 가 있으면 DB 를 먼저 띄우고 통과한다" width="100%">
</p>

같은 걸 Claude 에게 다섯 번은 설명했을 것이다. 테스트는 어떤 명령으로 돌리는지, 어느 폴더는 건드리면 안 되는지, 빌드에 왜 그 플래그가 필요한지. **claudentity 는 Claude 에게 주제마다 기억을 하나씩 준다. 그 기억이 아이덴티티이고, 모두 알아서 돌아간다.**

## 🪪 어떻게 움직이나

<p align="center">
  <img src="docs/assets/identities.svg" alt="프롬프트 셋이 각자 주제가 맞는 아이덴티티로 간다: backend, frontend, infra, 각자 자기 기억을 가진다" width="100%">
</p>

아이덴티티는 한 주제의 기억이다. `backend`, `frontend`, `infra` 처럼. 무엇을 위한 것인지, 그 주제에 대한 내 규칙, 그리고 배운 것을 담는다. 직접 관리할 일은 없다:

1. **알아서 고른다.** 지금 있는 폴더가 아니라 내가 무엇을 묻는지를 보고, 세션이 주제가 맞는 아이덴티티를 고른다. 어느 것인지는 한 줄로 알려 준다.
2. **알아서 불러온다.** 세션은 그 아이덴티티의 규칙과 아는 것을 안고 시작하고, 첫 프롬프트에 맞는 줄을 더 찾아 온다.
3. **알아서 배운다.** 일하는 동안 짧은 모델 호출 한 번이 다음 세션이 알아야 할 것을 남긴다: 명령, 규칙, 함정, 내가 고쳐 준 것. 그건 그 아이덴티티의 기억으로 들어간다. 첫 아이덴티티도 알아서 만들어진다.

## ✨ 무엇이 다른가

- 🗂️ **폴더가 아니라 주제로 기억한다.** 세션은 그 주제에 필요한 것만 안고 간다. `backend` 아이덴티티는 어느 저장소에서든 따라오고, 프론트엔드 일을 할 때 백엔드 메모를 헤치고 갈 일이 없다.
- 📌 **내 규칙은 늘 지킨다.** *"main 에 바로 push 하지 마"* 라고 하면, 그 아이덴티티의 모든 세션이 그 규칙을 본다.
- 📄 **내가 가진 평범한 markdown.** 모두 `~/.claudentity` 에 있다. 읽고, 고치고, git 에 둘 수 있다. DB 도, 서버도, 상주 프로세스도 없다.

## 📊 효과가 있나?

프로젝트 다섯 개에 함정을 하나씩 숨기고 (예: 환경 변수가 있어야 도는 테스트), 기억이 있는 세션 15번과 없는 세션 15번을 돌렸다:

|  | 기억 없이 | claudentity 와 함께 |
|---|:---:|:---:|
| 함정에 빠진 횟수 | 7 | **0** |
| 통과한 과제 | 11 / 15 | **15 / 15** |

공개 벤치마크에서는 멘토의 최신 코딩 규칙을 **0.99** 지키고 ([MemoryCode](https://arxiv.org/abs/2502.13791)), LOCOMO 에서 맞는 대화 턴을 recall@10 **0.65** 로 찾는다 (claude-mem 발표치 0.56). [결과 전체 →](docs/reference.ko.md#효과가-있나)

## 🚀 바로 시작

```
claude plugin marketplace add kjoonha/claudentity
claude plugin install claudentity@claudentity
```

끝이다. 평소처럼 일하면 된다. 무언가 배우면 프롬프트 위 한 줄이 알려 준다: `✦ backend · learned 3 today`.

<sub>Claude Code 2.1.322 이상, Python 3.8 이상 (표준 라이브러리만), git 이 필요하다.</sub>

## 🎛️ 직접 다루고 싶을 때

| 하고 싶은 것 | 입력 |
|---|---|
| 아는 것 보기 | `/claudentity:memory` |
| 지난 세션까지 찾기 | `/claudentity:memory search <단어>` |
| 규칙 더하기 | `/claudentity:memory pin <규칙>` |
| 틀린 내용 지우기 | `/claudentity:memory forget <내용>` |
| 아이덴티티를 팀과 함께 쓰기 | `/claudentity:team create <identity>` |
| 아이덴티티를 Codex, Cursor 에 주기 | `claudentity identity export <identity> --agents-md -o AGENTS.md` |

[모든 명령 →](docs/reference.ko.md#다루는-법)

## 👥 팀 아이덴티티

팀이 아이덴티티 하나를 프로젝트의 git 저장소로 함께 쓸 수 있다. 한 사람의 세션이 프로젝트에 대해 배운 것을 팀원 모두의 다음 세션이 안다. 아무도 명령을 칠 필요가 없다. 팀의 규칙은 pull request 로만 바뀐다. 내 개인 메모는 내 컴퓨터에 남는다.

프로젝트마다 직접 켜야 한다. 한 사람이 checkout 에서 `/claudentity:team create <identity>` 를 실행한다: 어떤 사실이 올라가고 나머지는 왜 남는지 보여 주고, 알 수 없으면 저장소가 비공개인지 묻고, `.claudentity/team.json` 파일을 pull request 로 제안한다. 그것이 merge 되면, 터미널에서 프로젝트를 연 팀원에게 연결할지 한 번 묻는다 (VS Code 와 Desktop 에서는 `/claudentity:team join`). 승낙하지 않으면 아무도 연결되지 않는다.

[무엇이 팀으로 가고 무엇이 남는지, 그리고 한계 →](docs/memory.ko.md#팀-아이덴티티)

## 📖 더 보기

- [레퍼런스](docs/reference.ko.md): 모든 명령, 벤치마크, claudentity 와 claude-mem 비교
- [동작 방식](docs/memory.ko.md): 설정, 내 언어로 찾기, 오프라인 설치

🔒 모두 내 컴퓨터에 남는다. 내가 연결한 팀 아이덴티티가 배운 것만은 팀의 저장소로 간다. 학습은 내 Claude 계정을 쓰고, 세션의 한 부분을 읽을 때마다 1~7센트쯤 든다 (긴 작업 세션 6개는 세션당 $0.20~$0.90 이었고, 그 뒤 40%쯤 싸졌다). 하루 상한은 [직접 정하지](docs/memory.ko.md#설정-claudentityconfigjson) 않는 한 없다. 아는 형식의 비밀번호, 토큰, 키는 학습기가 보기 전에 지운다.
