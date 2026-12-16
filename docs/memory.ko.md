# claudentity 자세히

[README](../README.ko.md) 는 짧은 안내다. 이 페이지는 claudentity 가 하는 일 전부, 설정, 오프라인 설치를 담는다.

## 동작 방식

아무 폴더에서 Claude Code 를 열면 된다. 따로 실행할 것은 없다. (아래의 `claudentity` 는 `sh <플러그인 폴더>/bin/claudentity` 이고 (python3 또는 python 으로 `bin/claudentity.py` 를 실행), Claude 가 알아서 실행한다. memory 명령은 `/claudentity:memory` 로, 아이덴티티 명령은 `/claudentity:identity` 로도 부른다.)

- **세션이 아이덴티티 (identity) 를 고른다.** 세션이 시작되면 아이덴티티 목록 (이름과 soul) 이 보인다. 세션은 폴더만이 아니라 요청의 성격을 보고 어느 아이덴티티가 맞는지 판단해 그 아이덴티티에 스스로 묶이고 (`claudentity be <identity>`), 그 soul 과 memory 로 일하며, 어느 아이덴티티로 일하는지 한 줄로 알려 준다. 맞는 아이덴티티가 없으면 그냥 일한다. 특정 아이덴티티로 일하라고 하면 그 아이덴티티에 묶인다. `claudentity be --none --session <id>` 로 묶음을 푼다. 묶을 때 아무것도 묻지 않는다: claudentity 의 mod 가 `claudentity be` 와 claudentity 의 읽기 명령 (`learned`, `why`, `recall`, `add`/`remove` 없는 `rules`, `learn status`, `identity list`, `wiki read`) 만, 명령 줄에 다른 것이 없을 때만 권한 확인 없이 허락한다.
- **memory 는 agent 가 아니라 hook 이 키운다.** Stop hook (세션의 첫 추출은 대화 기록이 `learn.first_kb` KB, 그 뒤로는 `learn.every_kb` KB 늘 때마다), PreCompact, SessionEnd 가 백그라운드에서 추출기를 띄운다: `learn.model` 로 `claude -p` 를 도구 없이 돌려, 요약한 대화 기록을 읽게 한다. 추출기는 그 아이덴티티의 다음 세션이 알아야 할 것을 제안한다: 빌드와 테스트 명령, 관례, 함정, 사용자의 정정, 되풀이할 작업의 절차. 일회성 작업은 담지 않는다. 그 아이덴티티의 memory 와 모든 page 를 통째로 본다 (24,000자까지, 넘으면 세션에 가장 맞는 page 줄 40개). 그래서 세션이 열지 않은 page 의 줄도 고칠 수 있다. `learn.min_chars` 보다 짧은 세션 (빈 세션, 한 줄짜리 세션) 은 모델을 부르지 않는다. 쓰는 것은 curator 뿐이다: 중복, 상한을 넘는 글, 프롬프트 인젝션처럼 읽히는 글, 비밀 값 (토큰, 키, 비밀번호, 비밀번호가 든 URL) 은 거절하고 (wiki 는 아이덴티티를 따라 모든 폴더와 내보낸 묶음으로 가므로, 비밀이 어디 있는지만 적어야 한다), 세션이 틀렸다고 보여 준 항목은 지운다 (추출 한 번에 최대 3개). hook 은 바로 돌아오며 턴을 막지 않는다.
- **아이덴티티는 재사용된다.** 무언가를 배운 첫 세션에서 첫 아이덴티티가 자동으로 만들어진다. 그 뒤에는 제안된 새 아이덴티티를 soul 이 가까운 기존 아이덴티티에 맞추고, 없을 때만 새로 만든다.
- **다른 세션에서 배운 것.** 아이덴티티에 묶인 세션은 그 아이덴티티가 다른 세션에서 배운 사실을 다음 프롬프트와 함께 받는다 (모델에게만 보인다. claudentity 의 mod 가 붙이며, 새것이 없는 프롬프트는 Python 을 띄우지 않는다).
- **어디서 보나.** 프롬프트 위의 한 줄 (`✦ <identity> · learned N today`, 오늘 추출에 든 비용이 0 보다 크면 함께 표시. 누르면 최근 사실이 ✕ 와 함께 펼쳐진다), statusline 의 한 행 (사용자의 `statusLine` 명령 출력 아래, `👤 <identity>  💬 <context 사용>%  🧠 <rules.md 사용>%  ✨ <오늘 배운 사실 수>`), `claudentity learned` (`--identity`, `--session`, `--since`, `--limit`, `--json`). `claudentity identity list` 는 아이덴티티별 soul, memory 크기, 최근 사실을 준다.
- **`/claudentity:memory`.** 최근 사실과 학습이 켜져 있는지 보여 준다. `/claudentity:memory search <단어>`, `rules`, `pin <규칙>`, `unpin <규칙>`, `forget <글>`, `undo`, `why <글>`, `pause`, `resume`, `exclude [폴더]`, `include [폴더]`, `status` 는 아래 명령과 같다.
- **`/claudentity:identity`.** 아이덴티티가 무엇을 위한 것인지 말하면 맞는 아이덴티티를 찾는다: 그대로 쓰거나, 이름을 바꾸거나 (soul 도 고친다), 새로 만든다 (`claudentity identity add <name> --about "<soul>"`). 그리고 이 세션이 그 아이덴티티로 일할지 묻는다. `/claudentity:identity list`, `rename <옛 이름> <새 이름>`, `remove <이름>`, `about <이름> <soul>` 은 `claudentity identity list`, `rename`, `remove`, `soul` 을 부른다. 아이덴티티는 그 wiki 폴더이고, 폴더 안의 `.id` 가 그 id 다 (한 번 쓰고 바꾸지 않는다). 세션, 배운 줄, undo, 일지는 이 id 로 남는다. 그래서 이름을 바꾸면 폴더 이름만 바뀌고 모두 따라간다: 묶인 세션은 새 이름으로 계속된다. 지우면 폴더를 지우지 않고 옆으로 옮긴다 (`<name>.removed-<시각>`): 같은 이름의 새 아이덴티티는 빈 채로 시작하고, 옮긴 폴더를 `<name>` 으로 되돌리면 배운 줄, 일지, undo 와 함께 그대로 돌아온다. id 이전에 지운 폴더는 되돌리면 새 id 를 받고, 예전에 배운 줄, 일지, undo 는 따라오지 않는다. 아이덴티티 폴더를 복사하면 같은 id 를 갖게 되어, 복사본의 `.id` 를 지울 때까지 (지우면 새 id 를 받는다) `claudentity identity` 는 멈추고 두 폴더를 알려 주며, 배운 것은 큐에서 기다리고, 세션 시작에 한 줄로 알리며, 나머지는 두 폴더를 모두 빼고 다른 아이덴티티로 계속 일한다. id 이전의 홈은 첫 명령에서 옮겨진다: `state.json` 에 있는 아이덴티티의 폴더는 이름에서 만든 id 를 받고 (wiki 를 함께 쓰는 기계끼리 같은 id 가 된다), 기록은 id 로 다시 쓰이며, `state.json` 은 `state.json.pre-ids` 가 된다. 폴더가 없는 이름의 기록 (id 이전에 지우거나 이름을 바꾼 아이덴티티) 은 그대로 둔다. `identities` 폴더가 없으면 (wiki 가 없을 때) 아무것도 바꾸지 않되, `state.json` 의 아이덴티티를 가리키는 기록이 하나도 없으면 그대로 끝낸다. 한 단계가 실패하면 (Windows 가 일지 폴더를 잡고 있을 때, hook 은 기다리지 않는다; 또는 일지가 이름과 id 둘 다로 있을 때) 먼저 할 일을 알리고 다음 명령에서 다시 한다 (hook 은 많아야 1분에 한 번). JSON 이 아닌 undo 기록은 그대로 둔다. 옮기기가 끝날 때까지 claudentity 는 다른 일을 하지 않는다: 명령은 "claudentity is updating its data" 로 거절하고, hook 은 아무것도 더하지 않으며 (세션 시작에 한 줄로 알린다), 큐의 배운 것은 기다린다.
- **멈춤, 제외, 상한.** `claudentity learn pause` 는 `claudentity learn resume` 까지 아무것도 배우지 않는다. `claudentity learn exclude [<폴더>]` (기본: 지금 폴더. `--remove` 로 되돌린다) 는 그 폴더와 그 아래의 세션을 절대 읽지 않는다 (고객사 저장소처럼). `learn.daily_usd` (기본 2.00) 는 그날 추출 비용이 그만큼 되면 그날은 더 추출하지 않으며, 프롬프트 위 줄이 한 번 알려 준다. `claudentity learn status` 는 이 모두와 오늘 비용을 보여 주고, 가장 최근 추출이 실패했으면 (claude 가 모르는 모델, 풀린 로그인) `last_error` 도 보여 주며, 그 뒤 세션의 프롬프트 위 줄이 한 번 알려 준다. 세션에서 claudentity 가 아예 시작하지 못하면 (`CLAUDENTITY_HOME` 이 쓸 수 있는 폴더가 아닐 때 등) 세션은 claudentity 없이 계속되고, Claude Code 가 시작할 때 `claudentity is off in this session: ...` 을 보여 준다.
- **되돌리기와 잊기.** `claudentity undo [--identity <identity>]` 는 가장 최근 추출이 쓴 것을 한 번만 되돌린다 (그 뒤 파일이 바뀌었으면 거절하고, 두 번째 `undo` 도 거절한다: 더 오래된 학습은 건드리지 않는다). `claudentity forget "<글>" [--identity <identity>]` 는 그 글을 담은 memory 항목이나 page 한 줄을 지우고, 그 사실의 태그가 붙은 일지 줄을 모두 지운다 (그 아이덴티티의 일지와 shared, unbound 일지에서: 추출기는 일지 줄 끝에 그 줄이 기대는 사실의 태그 `[f:1a2b3c4d]` 를 붙이며, 세션에는 보이지 않는다). user.md 의 사실은 모든 아이덴티티의 일지까지 따라가고, 그 사실이 바꾼 예전 표현의 태그도 함께 따른다. 태그 이전의 일지 줄은 그 사실과 통째로 같을 때만 (대소문자, 공백, 끝의 마침표는 무시) 지운다. 그 사실은 잊은 목록, claudentity 홈의 `learn/forgotten.json` 에 올라 잊은 글을 간직해 다시 배우지 않게 한다: 추출기는 어떤 말로도 다시 쓰지 말라는 말을 듣고, recall 은 그 태그가 붙은 일지 줄을 빼고 보여 준다. 그 줄을 다시 쓰면 (추출기, `wiki memory add`, `rules add`, import) 목록에서 빠지고, 사용자가 다른 말로 다시 가르칠 때도 빠진다 (추출기의 항목이 잊은 줄의 태그를 적는다). 태그 없는 일지 줄 중 검색이 찾은 것은 ref 와 함께 `candidates` 로 돌아오고, `claudentity forget --journal <ref> ...` 로 지운다 (`/claudentity:memory forget` 은 세션이 그렇게 하게 한다). forget 바로 뒤의 `undo` 는 그 줄과 일지 줄을 되돌리고 잊은 목록에서 뺀다. 사용자가 말로 잊으라고 해서 추출기가 지우는 것도 같다. 펼친 줄에서 사실 옆의 ✕ 는 `claudentity forget` 과 같다.
- **일지와 검색.** 추출할 때마다 그 부분에서 세션이 한 일과 남은 일을 한 줄에서 세 줄로 `~/.claudentity/journal/<identity id>/<YYYY-MM>.md` 에 남긴다 (아이덴티티에 묶이지 않은 세션은 `_unbound`). wiki 가 아니다: 어느 세션도 이것을 안고 시작하지 않으며, 작업의 진행 상황을 담아도 된다. 달별 파일은 `learn.journal_days` 가 지나면 지운다. curator 가 거절할 글 (인젝션, 비밀) 은 버린다. `claudentity recall <단어> [--identity <identity>] [--no-journal] [--limit N] [--json]` 은 모든 아이덴티티의 memory 와 page 줄, 공유 wiki, 일지를 찾아 (BM25, 한글은 두 글자씩) 맞는 순서로 보여 준다. 읽기만 한다. 세션은 snapshot 으로 답이 안 될 때 이것을 쓰라는 안내를 받고, claudentity 의 mod 가 권한 확인 없이 허락한다.
- **규칙과 사실.** 아이덴티티의 wiki 는 두 종류의 줄을 둔다. `rules.md` 는 사용자가 준 상시 규칙 ("main 에 바로 push 하지 마") 이다. 그 아이덴티티의 모든 세션이 통째로 보므로 2,200자 상한이 있고, 차면 새 규칙은 `memory.md` 에 사실로 남기고 프롬프트 위 줄이 사용자에게 규칙을 정리해 달라고 알린다 (`claudentity rules [add <글> | remove <조각>] [--identity <identity>]`, `/claudentity:memory rules`, `pin`, `unpin`. `--identity shared` 는 모든 아이덴티티의 규칙). `memory.md` 는 claudentity 가 배운 사실이며 상한이 없다. 세션의 snapshot 은 그 세션의 저장소에서 배운 사실을 먼저, 그다음 최신 것을 2,200자 안에서 보여 주고, 몇 개를 뺐는지 말한다. 세션의 첫 프롬프트에서 mod 가 그 프롬프트로 아이덴티티의 wiki 를 찾아, snapshot 에 없던 맞는 줄을 덧붙인다 (1,500자 이하, 세션마다 한 번). 추출기는 긴 `memory.md` 를 일부만 본다: snapshot 이 보여 주는 줄과 그 세션에 맞는 줄.
- **시간으로 찾기.** `claudentity recall --since 7d` (`12h`, 날짜도 된다. `--until` 도 같다) 는 그 기간에 배우거나 한 일만 본다. 단어 없이 부르면 최신 것부터 보여 준다. 찾는 단어는 wiki 의 단어다. 세션은 wiki 가 쓰는 말 (식별자, 명령, 영어로 쓰인 wiki 면 영어 용어) 로 찾으라는 안내를 받으므로, 질문은 세션이 스스로 옮긴다.
- **비공개 글.** 학습 모델이 세션을 읽기 전에 claudentity 는 `<private>...</private>` (닫지 않으면 그 메시지 끝까지) 와 curator 가 거절하는 비밀 값 (토큰, 키, 비밀번호) 을 지운다. claudentity 자신을 부르는 도구 호출 (forget, undo, rules, be 등) 과 그 출력도 빼므로, 잊게 한 사실을 그 명령에서 다시 읽어 들이지 않는다.
- **사실의 출처.** wiki 폴더마다 markdown 옆에 `.meta.json` 이 있다: page 마다 마지막으로 쓴 때와 pin 여부, 그리고 curator 가 쓴 줄마다 언제 어느 세션에서 배웠는지, 사용자가 말한 것인지 세션이 본 것인지, 어느 repo 와 파일에 관한 것인지. 진실의 원천은 markdown 이고, `.meta.json` 을 지우면 그 날짜와 출처만 사라진다. `claudentity why "<글>" [--identity <identity>] [--json]` 은 그 기록과 파일이 아직 맞는지 보여 준다. 세션이 시작될 때 claudentity 가 배운 뒤 파일이 바뀌었거나 없어졌거나 symbol 이 사라진 줄은 snapshot 에서 `[verify first: ...]` 가 붙는다 (page 줄은 짧은 `Verify first` 블록에). 검사는 파일을 읽기만 하며, 기록이 없는 줄과 import 한 줄은 표시하지 않는다. `claudentity identity export --no-provenance` 는 묶음에서 출처 기록을 뺀다.
- **다른 아이덴티티를 subagent 로.** 아이덴티티에 묶인 세션에서 요청에 다른 아이덴티티의 이름을 말하면, 세션이 `claudentity be <identity> --subagent` 가 찍는 머리글 (soul 과 snapshot) 을 붙여 그 아이덴티티를 subagent 로 돌린다. 그 subagent 가 배운 것은 그 아이덴티티에 쌓인다.
- **다른 아이덴티티의 페이지.** 아이덴티티에 묶인 세션은 다른 아이덴티티마다 soul 한 줄과 페이지 목차를 받고 시작한다. 요청이 다른 아이덴티티의 영역에 걸치면 맞는 페이지를 읽고 (`claudentity wiki read <page> --wiki <identity>`, 읽기만), 어느 아이덴티티의 페이지를 읽었는지 한 줄로 알려 준다.
- **git 으로 시작하기.** `claudentity identity import --from-git <repo> [--since "90 days ago"] [--as <name>] [--about "<soul>"] [--dry-run]` 은 저장소의 커밋 메시지 (diff 와 merge 는 빼고, 최신부터 최대 400개, 기본 최근 180일) 를 읽고 그 안에 적힌 규칙, 함정, 명령만 담는다. 커밋 메시지는 사용자의 말이 아니므로 `user` 사실을 만들지 않는다.
- **AGENTS.md.** `claudentity identity export <identity> --agents-md [-o AGENTS.md]` 는 아이덴티티의 soul, memory, page 를 AGENTS.md 형식 markdown 으로 쓴다. Codex, Cursor 처럼 AGENTS.md 를 읽는 에이전트용이다.
- **아이덴티티 공유.** `claudentity identity export <identity> [-o FILE]` 은 soul, memory, page 를 JSON 묶음 하나로 쓴다. `claudentity identity import <file|-> [--as <name>] [--keep-rules]` 는 묶음으로 아이덴티티를 만들거나 보탠다. 묶음은 누구 것이든 될 수 있어서 그 규칙은 사실로 들어온다. 내 묶음이면 `--keep-rules` 로 규칙 그대로 들인다. `claudentity identity import --from <CLAUDE.md|AGENTS.md|memory 폴더> [--as <name>] [--about "<soul>"] [--dry-run]` 은 기존 노트로 아이덴티티를 시작시킨다: 모델이 오래 갈 사실만 골라 담고, `--dry-run` 은 쓰지 않고 골라낸 것만 보여 준다.
- **wiki.** `~/.claudentity/wiki` (`wiki_path`). 아이덴티티마다 `wiki/identities/<identity>/` 에 (이 폴더가 아이덴티티다: 폴더 이름이 아이덴티티의 이름, 그 안의 `.id` 가 id. 손으로 만든 폴더도 아이덴티티가 된다) `soul.md` (200자 이하), `rules.md` (상시 규칙, 2,200자 이하), `memory.md` (짧은 사실, 상한 없음), `pages/<name>.md` (주제 하나씩, 6,000자 이하, `when:` 줄로 시작). 모든 아이덴티티가 공유하는 `wiki/shared/` 에 `user.md` (사용자의 선호, 1,375자 이하) 와 공유 `rules.md`, `memory.md`. import 한 번에 page 50개, 항목 100개까지.
- **wiki 직접 고치기.** 파일은 평범한 markdown 이라 아무 편집기로 고쳐도 된다. `claudentity wiki read|write|patch|memory|status|prune|archive|pin ... --wiki <identity|shared>` 는 같은 일을 curator 의 검사 (상한, 쓰기 전에 읽기, 중복, 인젝션과 비밀 검사, 바뀔 때마다 `log.md` 한 줄) 와 함께 한다. `claudentity wiki prune --apply` 는 오래 아무도 쓰지 않은 page 를 `.archive/` 로 옮긴다 (pin 한 page 는 제외). 저절로 돌지는 않는다.
- **권한 guard 없음.** claudentity 는 guard 를 더하지 않는다: 사용자의 권한 모드가 그대로 적용되고, claudentity 는 세션에서 아무것도 거절하지 않는다.

## 설정: `~/.claudentity/config.json`

없어도 된다. 있으면 적은 값만 기본값을 덮어쓴다. claudentity 는 파일을 `~/.claudentity` 에 둔다. 다른 폴더를 쓰려면 `~/.claude/settings.json` 의 `env` 에 `CLAUDENTITY_HOME` 을 넣는다.

```json
{
  "wiki_path": "~/.claudentity/wiki",
  "statusline": true,
  "icons": "emoji",
  "learn": {"model": "sonnet", "every_kb": 200, "first_kb": 50, "min_chars": 150, "daily_usd": 2.0,
            "enabled": true, "exclude": [], "journal_days": 90}
}
```

- `learn.model`: 세션을 읽고 사실을 제안하는 모델 (기본 `sonnet`. `opus`, `sonnet`, `haiku` 또는 전체 모델 id). memory bench 에서 haiku 는 sonnet 비용의 약 16분의 1 이고, 사실 11개 중 9개를 찾았다 (sonnet 10개, 정확도는 같다. [bench/memory/RESULTS.md](../bench/memory/RESULTS.md)).
- `learn.every_kb`: Stop hook 이 세션 도중에 추출하기까지 대화 기록이 늘어야 하는 KB (기본 `200`). `learn.first_kb` 는 세션의 첫 추출에 쓰는 같은 값 (기본 `50`, `0` 이면 `every_kb`). PreCompact 와 SessionEnd 는 항상 추출한다.
- `learn.min_chars`: 요약한 세션이 이보다 짧으면 모델을 부르지 않는다 (기본 `150`).
- `learn.daily_usd`: 오늘 추출 비용이 이만큼 되면 더 추출하지 않는다 (기본 `2.0`, `0` 이면 상한 없음).
- `learn.journal_days`: 일지의 달별 파일을 두는 기간 (기본 `90`, `0` 이면 일지 없음).
- `learn.enabled`: `false` 면 학습을 멈춘다 (`claudentity learn pause`). `learn.exclude`: claudentity 가 세션을 읽지 않는 폴더 (`claudentity learn exclude`).
- `wiki_path`: wiki 를 두는 곳.
- `statusline`: `false` 면 statusline 에 claudentity 행을 넣지 않는다 (터미널에서만 그려진다). 그 행은 사용자의 `statusLine` 명령 출력 아래에 붙고, 남는 줄이 없으면 마지막 줄 뒤에 붙으며, 폭이 모자라면 덜 중요한 항목부터 뺀다.
- `icons`: 그 행의 아이콘: `emoji` (기본), `nerd` (Nerd Font 의 Font Awesome 글리프), `plain` (어느 글꼴에나 있는 문자).

## 내 언어로 찾기 (선택: 임베딩)

따로 설치하지 않으면 `claudentity recall` 과 첫 프롬프트 검색은 단어로 찾는다. `claudentity setup embeddings` 는 작은 로컬 다국어 모델 (multilingual-e5-small, 약 120 MB) 을 더해, 한 언어로 한 질문이 다른 언어로 쓰인 wiki 줄을 찾게 한다: 한국어 질문이 영어 줄을 찾는다. 그러면 검색은 단어와 뜻 두 가지로 순위를 매겨 합치고 (순위 융합), 식별자만으로 된 질문 (`add_tax`, `SHOP_ENV`) 은 여전히 단어로만 매긴다. 아무것도 밖으로 나가지 않는다.

```
claudentity setup embeddings                 # 온라인 설치: onnxruntime, tokenizers, numpy 를 담은 venv 와 모델
claudentity setup embeddings --status        # 무엇이 설치됐는지, 시험 인코딩
claudentity setup embeddings --remove        # venv, 모델, 캐시 삭제
```

패키지는 claudentity 를 돌리는 Python 이 만든 전용 venv (`~/.claudentity/venv`, 또는 `$CLAUDENTITY_EMBED_HOME` 아래) 에 들어간다. 시스템 Python 은 건드리지 않는다. 벡터는 SQLite 캐시 (`~/.claudentity/index`, 또는 `$CLAUDENTITY_INDEX_HOME`) 다. 원본은 여전히 markdown 이고, 캐시가 없거나 깨지면 단어로 찾을 뿐이다.

인터넷 없는 곳: 인터넷 되는 기계에서 `claudentity setup embeddings --bundle DIR --platform linux --python 3.11` 로 그 플랫폼과 Python 버전에 맞는 wheel 과 모델을 한 폴더에 담는다. 폴더를 옮기고 (ftp 도 된다) `claudentity setup embeddings --from DIR` 를 실행한다.

## 설치 (인터넷 없는 곳, ftp 반입)

인터넷 되는 곳에서 묶음 하나를 만든다. 설치물은 이 폴더뿐이다 (패키지, daemon, DB 없음). 선택 기능인 임베딩은 위처럼 따로 묶는다. `core.autocrlf=false` 는 Windows 에서 만들어도 줄 끝을 LF 로 둔다.

```
git -c core.autocrlf=false archive --format=tar.gz -o claudentity.tar.gz HEAD .claude-plugin claudentity
```

반입한 곳에서 (Linux, tcsh 도 같다):

```
mkdir -p ~/.claude/plugins/marketplaces/claudentity && tar xzf claudentity.tar.gz -C ~/.claude/plugins/marketplaces/claudentity
claude plugin marketplace add ~/.claude/plugins/marketplaces/claudentity
claude plugin install claudentity@claudentity
```

GitHub 으로 받은 marketplace 와 같은 자리다. 플러그인은 이 폴더에서 읽히므로 지우지 않는다 (`claude plugin marketplace remove claudentity` 가 함께 지운다). 새 버전은 같은 폴더에 다시 풀고 `claude plugin marketplace update claudentity` 를 부른다.

## 업데이트

`claude plugin marketplace update claudentity` 다음에 `claude plugin update claudentity@claudentity`.

## 개발

```
cd claudentity/bin && python -m unittest discover -p "test_*.py"   # 명령줄 테스트
claude plugin test claudentity                                     # mod (프롬프트 위 줄, statusline 행) 테스트
python bench/memory/eval.py outcome --dry-run                      # 기억 bench (--dry-run 없으면 유료)
```

`claudentity/bin/claudentity.py` 가 명령줄이다: `core.py` (경로, 상태, parser), `basic.py` (묶기와 hook), `identity.py` (아이덴티티와 wiki 명령), `learn.py` (추출, curator, recall), `wiki.py`, `prov.py`, `recall.py`, 그리고 선택 기능인 `embed.py`, `setup_embed.py`. Python 3.8 이상, 표준 라이브러리만 쓴다.
