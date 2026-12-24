# claudentity 자세히

[README](../README.ko.md) 는 짧은 안내다. 이 페이지는 claudentity 가 하는 일 전부, 설정, 오프라인 설치를 담는다.

## 동작 방식

아무 폴더에서 Claude Code 를 열면 된다. 따로 실행할 것은 없다. (아래의 `claudentity` 는 `sh <플러그인 폴더>/bin/claudentity` 이고 (python3 또는 python 으로 `bin/claudentity.py` 를 실행), Claude 가 알아서 실행한다. memory 명령은 `/claudentity:memory` 로, 아이덴티티 명령은 `/claudentity:identity` 로도 부른다.)

- **세션이 아이덴티티 (identity) 를 고른다.** 세션이 시작되면 아이덴티티 목록 (이름과 soul) 이 보인다. 세션은 폴더만이 아니라 요청의 성격을 보고 어느 아이덴티티가 맞는지 판단해 그 아이덴티티에 스스로 묶이고 (`claudentity be <identity>`), 그 soul 과 memory 로 일하며, 어느 아이덴티티로 일하는지 한 줄로 알려 준다. 맞는 아이덴티티가 없으면 그냥 일한다. (예외 하나: 팀에 연결한 프로젝트에서는 세션이 그 팀의 아이덴티티로 시작한다. [팀 아이덴티티](#팀-아이덴티티) 참고.) 특정 아이덴티티로 일하라고 하면 그 아이덴티티에 묶인다. `claudentity be --none --session <id>` 로 묶음을 푼다. 묶을 때 아무것도 묻지 않는다: claudentity 의 mod 가 `claudentity be` 와 claudentity 의 읽기 명령 (`learned`, `why`, `recall`, `add`/`remove` 없는 `rules`, `learn status`, `identity list`, `wiki read`) 만, 명령 줄에 다른 것이 없을 때만 권한 확인 없이 허락한다. Bash 도구와, Windows 의 Claude Code 가 쓰는 PowerShell 도구 모두 그렇고, 각각 그 shell 의 규칙대로 읽는다. 통과하는 것은 평범한 명령 하나뿐이다: 이름만 적은 `python` 이나 `sh`, 또는 claudentity 를 돌리는 바로 그 Python 의 경로 (세션의 시작 글이 알려 주는 것), 그다음 claudentity 자신의 파일, 그다음 위 명령 가운데 하나와 줄이지 않은 옵션 (한 번씩), 그리고 종류에 맞는 값이다 (세션 id, 아이덴티티, 페이지는 이름이지 경로가 아니다). 와일드카드, `~`, 변수, 이스케이프는 따옴표 안에서도 통과하지 못하고, PowerShell 에서는 글자, 숫자, 몇 가지 기호만 통과한다. Bash 에서만 예외가 하나 있다: `recall "how do I deploy?"` 처럼 `recall` 과 `why` 의 검색어는 따옴표 안에 `?`, `*`, `[`, `~` 를 담을 수 있다. 다만 `?`, `*`, `[` 가 든 검색어에 `/` 가 있거나 드라이브로 시작하면 묻는다. 그 밖의 모든 것은 평소의 권한 확인으로 간다.
- **일반 습관은 모든 세션에 간다.** 무슨 일을 하든 통하는 것 (`user.md`, 곧 사용자의 취향과 정정, 그리고 공용 `rules.md`) 은 아이덴티티가 없는 세션의 시작 글에도 들어간다. 첫 아이덴티티가 생기기 전에도 그렇다. 세션이 나중에 아이덴티티에 묶이면 이미 보여 준 것은 되풀이하지 않는다. 학습을 멈춘 동안, 제외한 폴더, 그리고 `config.json` 에 잘못이 있는 동안 (무엇을 제외했는지 알 수 없다) 에는 넣지 않는다: 거기서 아이덴티티 없는 세션은 그냥 시작한다. 공용 사실 (`memory.md`) 은 습관이 아니므로 검색으로 찾는다.
- **memory 는 agent 가 아니라 hook 이 키운다.** Stop hook (Claude Code 가 대화 기록에 스스로 남기는 기록은 빼고, 세션의 첫 추출은 대화가 `learn.first_kb` KB, 그 뒤로는 `learn.every_kb` KB 늘 때마다), PreCompact, SessionEnd 가 백그라운드에서 추출기를 띄운다: `learn.model` 로 `claude -p` 를 도구 없이 돌려, 요약한 대화 기록을 읽게 한다. 추출기는 그 아이덴티티의 다음 세션이 알아야 할 것을 제안한다: 빌드와 테스트 명령, 관례, 함정, 되풀이할 작업의 절차, 그리고 사용자의 정정 하나하나를 뒤의 작업에도 통할 습관으로 (한 곳에 대한 정정은 그곳에 대한 사실로만). 일회성 작업도, 세션이 방금 만든 것도 담지 않는다: 그건 코드와 일지가 보여 준다. 사실과 일지는 어떤 언어로 일하든 영어로 적어, 한 번의 검색으로 모두 찾게 하고 한 프로젝트의 일지에 언어가 섞이지 않게 한다. 그 아이덴티티의 memory 와 모든 page 를 통째로 본다 (24,000자까지, 넘으면 세션에 가장 맞는 page 줄 40개). 그래서 세션이 열지 않은 page 의 줄도 고칠 수 있다. `learn.min_chars` 보다 짧은 세션 (빈 세션, 한 줄짜리 세션) 은 모델을 부르지 않는다. 쓰는 것은 curator 뿐이다: 중복, 상한을 넘는 글, 프롬프트 인젝션처럼 읽히는 글, 비밀 값 (토큰, 키, 비밀번호, 비밀번호가 든 URL) 은 거절하고 (wiki 는 아이덴티티를 따라 모든 폴더와 내보낸 묶음으로 가므로, 비밀이 어디 있는지만 적어야 한다), 세션이 틀렸다고 보여 준 항목은 지운다 (추출 한 번에 최대 3개). hook 은 바로 돌아오며 턴을 막지 않는다.
- **끊긴 세션은 나중에 따라잡는다.** 터미널을 닫거나 PC 가 바쁘면 SessionEnd 가 끝까지 돌지 못할 수 있다. 그래서 그 뒤에 시작하는 세션이 앞선 세션들이 읽히지 않은 채 남긴 부분을 백그라운드에서 찾아 추출한다: 30분 동안 바뀌지 않은 대화 기록만, 7일보다 오래된 말은 빼고, 모든 세션을 합쳐 한 시간에 모델 호출 3번까지, `learn.daily_usd` 안에서. `learn.min_chars` 보다 짧은 부분은 뒤에 이어질 말을 위해 읽지 않은 채 둔다. 비용이 들었거나, 시간이 초과됐거나, 쓸 만한 답을 주지 못한 호출이 3번이면 그 부분은 포기한다. 풀린 로그인, 끊긴 네트워크, 틀린 모델은 세지 않는다. 이 기능이 들어온 뒤 처음 세션을 시작한 때 (`learn/catch-up-since`) 보다 먼저 한 말은 따라잡지 않는다: 그 업데이트 전에 잃은 세션의 끝부분은 되찾지 못한다. 비용 없이 실패한 부분은 다른 부분들 다음에 다시 물어본다. `learn/catch-up-since` 가 미래의 시각이면 (PC 시계가 늦거나, 전에 앞서 있었으면) 그때까지 아무것도 따라잡지 않으며, `claudentity learn status` 가 그 사실과 할 일을 알려 준다. 알려진 한계: claudentity 0.3.0 으로 되돌아가 거기서 학습을 멈추거나 폴더를 제외한 뒤 다시 업데이트하면, 그 사이에 한 말이 잃은 끝부분처럼 보여 읽힐 수 있다. 두 번째 업데이트 전에 `learn/catch-up-since` 를 지우면 다음 세션 시작이 새로 쓴다.
- **잊게 한 것은 잊힌 채로 있다.** 잊게 한 줄은 그 전에 한 말에서 다시 쓰이지 않으며, 그 말을 아무리 늦게 읽어도 같다. 세션이 잊게 하기 전에도 후에도 말을 했으면, 학습 모델이 다시 가르친 것이라고 밝힐 때만 그 줄이 돌아온다. 같은 사실을 다른 말로 쓴 줄은 학습 모델이 같은 것이라고 밝힐 때만 거절된다. `claudentity rules remove` (`/claudentity:memory unpin`) 도 그 규칙을 잊은 목록에 넣는다. `claudentity rules add` 나 `restore` 가 목록에서 뺀다.
- **"기억해" 에는 파일이 필요 없다.** 모든 세션은 시작할 때, 사용자가 가르친 것은 claudentity 가 간직한다는 말을 듣는다. 그래서 기억해 달라는 부탁을 받은 세션은 그렇게 답하고, 파일을 지정하지 않는 한 프로젝트의 `CLAUDE.md` 에 적지 않는다. 배우기를 멈춘 동안, 제외한 폴더, `config.json` 에 잘못이 있는 동안에는 이 말을 하지 않는다.
- **아이덴티티는 재사용된다.** 무언가를 배운 첫 세션에서 첫 아이덴티티가 자동으로 만들어진다. 그 뒤에는 제안된 새 아이덴티티를 soul 이 가까운 기존 아이덴티티에 맞추고, 없을 때만 새로 만든다.
- **다른 세션에서 배운 것.** 아이덴티티에 묶인 세션은 그 아이덴티티가 다른 세션에서 배운 사실을 다음 프롬프트와 함께 받는다 (모델에게만 보인다. claudentity 의 mod 가 붙이며, 새것이 없는 프롬프트는 Python 을 띄우지 않는다).
- **어디서 보나.** 프롬프트 위의 한 줄 (`✦ <identity> · learned N today`, 이 세션의 추출에 든 비용이 0 보다 크면 함께 표시. 누르면 최근 사실이 ✕ 와 함께 펼쳐진다), statusline 의 한 행 (사용자의 `statusLine` 명령 출력 아래, `👤 <identity>  💬 <context 사용>%  🧠 <rules.md 사용>%  ✨ <오늘 배운 사실 수>  💲<이 세션의 학습 비용>`), `claudentity learned` (`--identity`, `--session`, `--since`, `--limit`, `--json`). `claudentity identity list` 는 아이덴티티별 soul, memory 크기, 최근 사실을 준다.
- **`/claudentity:memory`.** 최근 사실과 학습이 켜져 있는지 보여 준다. `/claudentity:memory search <단어>`, `rules`, `pin <규칙>`, `unpin <규칙>`, `forget <글>`, `undo`, `why <글>`, `pause`, `resume`, `exclude [폴더]`, `include [폴더]`, `status` 는 아래 명령과 같다.
- **`/claudentity:identity`.** 아이덴티티가 무엇을 위한 것인지 말하면 맞는 아이덴티티를 찾는다: 그대로 쓰거나, 이름을 바꾸거나 (soul 도 고친다), 새로 만든다 (`claudentity identity add <name> --about "<soul>"`). 그리고 이 세션이 그 아이덴티티로 일할지 묻는다. `/claudentity:identity list`, `rename <옛 이름> <새 이름>`, `remove <이름>`, `about <이름> <soul>` 은 `claudentity identity list`, `rename`, `remove`, `soul` 을 부른다. 아이덴티티는 그 wiki 폴더이고, 폴더 안의 `.id` 가 그 id 다 (한 번 쓰고 바꾸지 않는다). 세션, 배운 줄, undo, 일지는 이 id 로 남는다. 그래서 이름을 바꾸면 폴더 이름만 바뀌고 모두 따라간다: 묶인 세션은 새 이름으로 계속된다. 지우면 폴더를 지우지 않고 옆으로 옮긴다 (`<name>.removed-<시각>`): 같은 이름의 새 아이덴티티는 빈 채로 시작하고, 옮긴 폴더를 `<name>` 으로 되돌리면 배운 줄, 일지, undo 와 함께 그대로 돌아온다. id 이전에 지운 폴더는 되돌리면 새 id 를 받고, 예전에 배운 줄, 일지, undo 는 따라오지 않는다. 아이덴티티 폴더를 복사하면 같은 id 를 갖게 되어, 복사본의 `.id` 를 지울 때까지 (지우면 새 id 를 받는다) `claudentity identity` 는 멈추고 두 폴더를 알려 주며, 배운 것은 큐에서 기다리고, 세션 시작에 한 줄로 알리며, 나머지는 두 폴더를 모두 빼고 다른 아이덴티티로 계속 일한다.
- **멈춤, 제외, 상한.** `claudentity learn pause` 는 `claudentity learn resume` 까지 아무것도 배우지 않는다. 그 사이 세션이 한 말은 나중에도 읽지 않는다 (계속 열려 있던 세션이 멈추기 전에 했고 아직 읽히지 않은 말도 마찬가지다). `claudentity learn exclude [<폴더>]` (기본: 지금 폴더. `--remove` 로 되돌린다) 는 그 폴더와 그 아래의 세션을 절대 읽지 않는다 (고객사 저장소처럼). `--remove` 뒤에도 그 전에 거기서 한 말은 읽지 않는다. `learn.daily_usd` (기본 0: 상한 없음) 는 모든 세션을 합친 그날 추출 비용이 그만큼 되면 그날은 더 추출하지 않으며, 프롬프트 위 줄이 한 번 알려 준다. `claudentity learn status` 는 이 모두와 오늘 비용을 보여 주고, 가장 최근 추출이 실패했으면 (claude 가 모르는 모델, 풀린 로그인) `last_error` 도 보여 주며, 그 뒤 세션의 프롬프트 위 줄이 한 번 알려 준다. 다른 줄이 없는, 아이덴티티 없는 세션에서는 가장 최근 추출이 최근 7일 안에 실패한 것인 동안 그 날짜와 함께 계속 알려 준다 (한 번도 성공하지 못하는 학습은 첫 아이덴티티도 만들지 못한다). 학습을 멈춘 동안과 제외한 폴더에서는 알리지 않는다. Claude Code 가 업데이트하는 몇 초 동안은 `claude` 가 없다: 추출은 1분까지 기다리고, 5분 넘게 여러 추출에 걸쳐 계속 없을 때만 그 줄이 알린다. 계정의 사용 한도에 닿은 것은 실패가 아니다: 그 부분은 기다렸다가 한도가 풀린 뒤에 읽는다. 만료된 로그인은 Claude Code 가 직접 로그인을 요청하므로 그 줄에서 알리지 않는다. 세션에서 claudentity 가 아예 시작하지 못하면 (`CLAUDENTITY_HOME` 이 쓸 수 있는 폴더가 아닐 때 등) 세션은 claudentity 없이 계속되고, Claude Code 가 시작할 때 `claudentity is off in this session: ...` 을 보여 준다.
- **되돌리기와 잊기.** `claudentity undo [--identity <identity>]` 는 가장 최근 추출이 쓴 것을 한 번만 되돌린다 (그 뒤 파일이 바뀌었으면 거절하고, 두 번째 `undo` 도 거절한다: 더 오래된 학습은 건드리지 않는다). `claudentity forget "<글>" [--identity <identity>]` 는 그 글을 담은 memory 항목이나 page 한 줄을 지우고, 그 사실의 태그가 붙은 일지 줄을 모두 지운다 (그 아이덴티티의 일지와 shared, unbound 일지에서: 추출기는 일지 줄 끝에 그 줄이 기대는 사실의 태그 `[f:1a2b3c4d]` 를 붙이며, 세션에는 보이지 않는다). user.md 의 사실은 모든 아이덴티티의 일지까지 따라가고, 그 사실이 바꾼 예전 표현의 태그도 함께 따른다. 태그 이전의 일지 줄은 그 사실과 통째로 같을 때만 (대소문자, 공백, 끝의 마침표는 무시) 지운다. 그 사실은 잊은 목록, claudentity 홈의 `learn/forgotten.json` 에 올라 잊은 글을 간직해 다시 배우지 않게 한다: 추출기는 어떤 말로도 다시 쓰지 말라는 말을 듣고, recall 은 그 태그가 붙은 일지 줄을 빼고 보여 준다. 그 줄을 다시 쓰면 (추출기, `wiki memory add`, `rules add`, import) 목록에서 빠지고, 사용자가 다른 말로 다시 가르칠 때도 빠진다 (추출기의 항목이 잊은 줄의 태그를 적는다). 태그 없는 일지 줄 중 검색이 찾은 것은 ref 와 함께 `candidates` 로 돌아오고, `claudentity forget --journal <ref> ...` 로 지운다 (`/claudentity:memory forget` 은 세션이 그렇게 하게 한다). forget 바로 뒤의 `undo` 는 그 줄과 일지 줄을 되돌리고 잊은 목록에서 뺀다. 사용자가 말로 잊으라고 해서 추출기가 지우는 것도 같다. 펼친 줄에서 사실 옆의 ✕ 는 `claudentity forget` 과 같다.
- **일지와 검색.** 추출할 때마다 그 부분에서 세션이 한 일과 남은 일을 한 줄에서 세 줄로 `~/.claudentity/journal/<identity id>/<YYYY-MM>.md` 에 남긴다 (아이덴티티에 묶이지 않은 세션은 `_unbound`). wiki 가 아니다: 어느 세션도 이것을 안고 시작하지 않으며, 작업의 진행 상황을 담아도 된다. 달별 파일은 `learn.journal_days` 가 지나면 지운다. curator 가 거절할 글 (인젝션, 비밀) 은 버린다. `claudentity recall <단어> [--identity <identity>] [--no-journal] [--limit N] [--json]` 은 모든 아이덴티티의 memory 와 page 줄, 공유 wiki, 일지를 찾아 (BM25, 한글은 두 글자씩) 맞는 순서로 보여 준다. 읽기만 한다. 세션은 snapshot 으로 답이 안 될 때 이것을 쓰라는 안내를 받고, claudentity 의 mod 가 권한 확인 없이 허락한다.
- **규칙과 사실.** 아이덴티티의 wiki 는 두 종류의 줄을 둔다. `rules.md` 는 사용자가 준 상시 규칙 ("main 에 바로 push 하지 마") 이다. 이런 작업을 여기서 어떻게 하는지 말한 정정 ("여기서 오류는 던지지 않고 돌려준다") 도 규칙이다. 팀 아이덴티티에서는 그런 정정을 사실로 둔다: 사실은 팀원에게 바로 가지만 규칙은 pull request 로만 가기 때문이다. 그 아이덴티티의 모든 세션이 통째로 보므로 2,200자 상한이 있고, 차면 새 규칙은 `memory.md` 에 사실로 남기고 프롬프트 위 줄이 사용자에게 규칙을 정리해 달라고 알린다 (`claudentity rules [add <글> | remove <조각>] [--identity <identity>]`, `/claudentity:memory rules`, `pin`, `unpin`. `--identity shared` 는 모든 아이덴티티의 규칙). `memory.md` 는 claudentity 가 배운 사실이며 상한이 없다. 세션의 snapshot 은 그 세션의 저장소에서 배운 사실을 먼저, 그다음 최신 것을 2,200자 안에서 보여 주고, 몇 개를 뺐는지 말한다. 세션의 첫 프롬프트에서 mod 가 그 프롬프트로 아이덴티티의 wiki 를 찾아, snapshot 에 없던 맞는 줄을 덧붙인다 (1,500자 이하, 세션마다 한 번). 추출기는 긴 `memory.md` 를 일부만 본다: snapshot 이 보여 주는 줄과 그 세션에 맞는 줄.
- **시간으로 찾기.** `claudentity recall --since 7d` (`12h`, 날짜도 된다. `--until` 도 같다) 는 그 기간에 배우거나 한 일만 본다. 단어 없이 부르면 최신 것부터 보여 준다. 찾는 단어는 wiki 의 단어다. 세션은 wiki 가 쓰는 말 (식별자, 명령, 영어로 쓰인 wiki 면 영어 용어) 로 찾으라는 안내를 받으므로, 질문은 세션이 스스로 옮긴다.
- **비공개 글.** 학습 모델이 세션을 읽기 전에 claudentity 는 `<private>...</private>` (닫지 않으면 그 메시지 끝까지) 와 curator 가 거절하는 비밀 값 (토큰, 키, 비밀번호) 을 지운다. claudentity 자신을 부르는 도구 호출 (forget, undo, rules, be 등) 과 그 출력도 빼므로, 잊게 한 사실을 그 명령에서 다시 읽어 들이지 않는다. 사용자나 상위 폴더의 지침 파일 (`CLAUDE.md`, `CLAUDE.local.md`, rules, `AGENTS.md`) 도 학습 모델에 주지 않는다. 조직이 관리하는 파일만은 뺄 수 없다.
- **사실의 출처.** wiki 폴더마다 markdown 옆에 `.meta.json` 이 있다: page 마다 마지막으로 쓴 때와 pin 여부, 그리고 curator 가 쓴 줄마다 언제 어느 세션에서 배웠는지, 사용자가 말한 것인지 세션이 본 것인지, 어느 repo 와 파일에 관한 것인지. 진실의 원천은 markdown 이고, `.meta.json` 을 지우면 그 날짜와 출처만 사라진다. `claudentity why "<글>" [--identity <identity>] [--json]` 은 그 기록과 파일이 아직 맞는지 보여 준다. 세션이 시작될 때 claudentity 가 배운 뒤 파일이 바뀌었거나 없어졌거나 symbol 이 사라진 줄은 snapshot 에서 `[verify first: ...]` 가 붙는다 (page 줄은 짧은 `Verify first` 블록에). 검사는 파일을 읽기만 하며, 기록이 없는 줄과 import 한 줄은 표시하지 않는다. `claudentity identity export --no-provenance` 는 묶음에서 출처 기록을 뺀다.
- **다른 아이덴티티를 subagent 로.** 아이덴티티에 묶인 세션에서 요청에 다른 아이덴티티의 이름을 말하면, 세션이 `claudentity be <identity> --subagent` 가 찍는 머리글 (soul 과 snapshot) 을 붙여 그 아이덴티티를 subagent 로 돌린다. 그 subagent 가 배운 것은 그 아이덴티티에 쌓인다.
- **다른 아이덴티티의 페이지.** 아이덴티티에 묶인 세션은 다른 아이덴티티마다 soul 한 줄과 페이지 목차를 받고 시작한다. 요청이 다른 아이덴티티의 영역에 걸치면 맞는 페이지를 읽고 (`claudentity wiki read <page> --wiki <identity>`, 읽기만), 어느 아이덴티티의 페이지를 읽었는지 한 줄로 알려 준다.
- **git 으로 시작하기.** `claudentity identity import --from-git <repo> [--since "90 days ago"] [--as <name>] [--about "<soul>"] [--dry-run]` 은 저장소의 커밋 메시지 (diff 와 merge 는 빼고, 최신부터 최대 400개, 기본 최근 180일) 를 읽고 그 안에 적힌 규칙, 함정, 명령만 담는다. 커밋 메시지는 사용자의 말이 아니므로 `user` 사실을 만들지 않는다.
- **AGENTS.md.** `claudentity identity export <identity> --agents-md [-o AGENTS.md]` 는 아이덴티티의 soul, memory, page 를 AGENTS.md 형식 markdown 으로 쓴다. Codex, Cursor 처럼 AGENTS.md 를 읽는 에이전트용이다.
- **아이덴티티 공유.** `claudentity identity export <identity> [-o FILE]` 은 soul, memory, page 를 JSON 묶음 하나로 쓴다. `claudentity identity import <file|-> [--as <name>] [--keep-rules]` 는 묶음으로 아이덴티티를 만들거나 보탠다. 묶음은 누구 것이든 될 수 있어서 그 규칙은 사실로 들어온다. 내 묶음이면 `--keep-rules` 로 규칙 그대로 들인다. `claudentity identity import --from <CLAUDE.md|AGENTS.md|memory 폴더> [--as <name>] [--about "<soul>"] [--dry-run]` 은 기존 노트로 아이덴티티를 시작시킨다: 모델이 오래 갈 사실만 골라 담고, `--dry-run` 은 쓰지 않고 골라낸 것만 보여 준다.
- **wiki.** `~/.claudentity/wiki` (`wiki_path`). 아이덴티티마다 `wiki/identities/<identity>/` 에 (이 폴더가 아이덴티티다: 폴더 이름이 아이덴티티의 이름, 그 안의 `.id` 가 id. 손으로 만든 폴더도 아이덴티티가 된다) `soul.md` (200자 이하), `rules.md` (상시 규칙, 2,200자 이하), `memory.md` (짧은 사실, 상한 없음), `pages/<name>.md` (주제 하나씩, 6,000자 이하, `when:` 줄로 시작). 모든 아이덴티티가 공유하는 `wiki/shared/` 에 `user.md` (사용자의 선호, 1,375자 이하) 와 공유 `rules.md`, `memory.md`. import 한 번에 page 50개, 항목 100개까지.
- **wiki 직접 고치기.** 파일은 평범한 markdown 이라 아무 편집기로 고쳐도 된다. `claudentity wiki read|write|patch|memory|status|prune|archive|pin ... --wiki <identity|shared>` 는 같은 일을 curator 의 검사 (상한, 쓰기 전에 읽기, 중복, 인젝션과 비밀 검사, 바뀔 때마다 `log.md` 한 줄) 와 함께 한다. `claudentity wiki prune --apply` 는 오래 아무도 쓰지 않은 page 를 `.archive/` 로 옮긴다 (pin 한 page 는 제외). 저절로 돌지는 않는다.
- **권한 guard 없음.** claudentity 는 guard 를 더하지 않는다: 사용자의 권한 모드가 그대로 적용되고, claudentity 는 세션에서 아무것도 거절하지 않는다.

## 팀 아이덴티티

아이덴티티를 팀에 연결할 수 있다. 그러면 그 세션들이 프로젝트에 대해 배운 것을 팀원 모두의 다음 세션이 안다. 아무도 명령을 칠 필요가 없다. 내가 승낙하지 않으면 아무것도 연결되지 않으며, 프로젝트마다 따로 승낙한다. 명령은 [레퍼런스](reference.ko.md#팀-아이덴티티)에 있고, `/claudentity:team` 이 대신 실행하며 단계마다 먼저 묻는다.

- **어디에 있나.** 팀의 사실 (`memory.md`, `pages/`, 출처 기록, 잊은 목록) 은 git 저장소의 `claudentity` 브랜치에 있다. 기본은 프로젝트 자신의 저장소다. 이 브랜치는 코드와 이력이 이어지지 않는다. claudentity 가 알아서 push 하고, 커밋에는 `[skip ci]` 가 붙는다. 팀의 soul, 규칙, 안내 파일 `.claudentity/team.json` 은 기본 브랜치에 있고 pull request 로 바뀐다. 내 컴퓨터에서 claudentity 는 자기 복사본 `~/.claudentity/team/<identity id>/` 에서만 git 을 쓴다. 내 checkout, 그 브랜치와 hook 은 건드리지 않는다.
- **개인 메모와 팀 지식.** 연결된 아이덴티티는 wiki 두 개를 읽는다: 팀의 것, 그리고 `wiki/identities/<name>/` 의 자기 폴더. 자기 폴더는 내 개인 메모가 되어 이 컴퓨터에만 남는다. 세션은 둘 다 보며 어느 쪽인지 표시된다 (`memory.md of team shop`, `memory.md of identity shop (only on this machine)`). 이 컴퓨터에 대해 둘이 어긋나면 개인 메모를 따른다. `user.md`, 공유 wiki, 일지는 공유하지 않는다. `why` 는 팀 사실이 어느 팀원의 세션에서 왔는지 알려 준다.
- **팀 만들기.** checkout 에서 `claudentity team create <identity> --plan` 이 아이덴티티의 줄마다 태그를 붙여 보여 준다: 올라갈 수 있는 것, 남는 것과 그 이유. 내가 고른다. `team create <identity> --private --tags <태그> --rules <태그>` 는 고른 줄을 `claudentity` 브랜치에 올리고, 고른 규칙, soul, `.claudentity/team.json` 을 `claudentity-rules/<id>` 브랜치로 제안한다. `gh` 가 설치되고 로그인되어 있으면 pull request 가 되고, 아니면 git 서비스가 알려 준 링크나, pull request 를 만들 브랜치를 알려 준다. `host/owner/repo` 꼴의 주소면 create 가 `gh` 에게 저장소가 공개인지 묻는다. `gh` 가 공개라고 하면 `--public` 일 때만 진행한다. 아무도 알 수 없으면 `--private` 이나 `--public` 을 말할 때까지 멈춘다. `--repo <git URL>` 은 팀을 다른 저장소에 둔다. 그때는 출력된 `team.json` 을 내가 프로젝트에 넣는다. 중간에 멈춘 create 는 다시 실행하면 마저 끝난다.
- **연결하기.** 그 pull request 가 merge 되면, `.claudentity/team.json` 이 있는 checkout 에서 연 세션이 첫 프롬프트와 함께 한 번 묻는다: 저장소 주소, 사실이 알아서 올라간다는 것, 팀 규칙이 적용된다는 것, 내 git 이름이 남는다는 것, 올라간 것은 git 이력에 남는다는 것, 비밀은 걸러 내지만 확실하지는 않다는 것. "Join" 은 `team join` 을, "No, never" 는 `team decline` 을 실행하고, 그 밖의 답은 아무것도 실행하지 않는다. 한 팀은 한 컴퓨터에서 한 번만 묻는다. 사람이 프롬프트 앞에 있는 터미널 세션만 묻는다: `claude -p`, SDK, VS Code, Desktop 에서는 묻지 않으므로 `/claudentity:team join` 을 쓴다. 안내 파일만으로는 아무것도 연결하지도 받지도 않는다: 세션이 물을 수 있게 할 뿐이다. 같은 이름의 아이덴티티가 있으면, 그것을 그 팀의 내 개인 메모로 삼을지 (`--into`), 여기서 팀을 다른 이름으로 둘지 (`--as`) 묻는다. `--into` 로 연결하면 연결된 동안 팀의 soul 이 그 아이덴티티의 soul 자리를 대신한다. join 이 그렇게 알려 주고, `team leave` 가 원래 soul 을 되돌려 놓는다. 저장소에 권한이 없으면 그렇다고 말하고, 아무것도 연결하지 않으며, 다시 묻지 않는다. 연결한 뒤로 그 프로젝트의 세션은 팀 아이덴티티로 시작하고, 요청이 다른 아이덴티티에 분명히 맞을 때만 그쪽에 묶인다.
- **무엇이 팀으로 가나.** 배운 줄이 알아서 올라가는 것은 다음이 모두 맞을 때뿐이다: 추출기가 `team` 이라고 표시했다 (기준: 다른 팀원이 저장소를 새로 clone 해도 맞는가? 애매하면 `me`). 세션이 이 팀을 가리키는 `.claudentity/team.json` 이 있는 checkout, 또는 팀을 만든 checkout 에서 일했다. 공유 전 검사를 통과했다. 팀이 비공개다 (`auto`). 나머지는 개인 메모에 남고, `team held` 가 이유와 함께 보여 준다:
  - `me`: 나나 이 컴퓨터에 관한 것 (내 포트, 내가 설치한 버전, 내 설정).
  - `folder`: 세션이 다른 곳에서 일했다 (팀 아이덴티티는 어느 폴더에서든 일할 수 있고, 거기서 배운 것은 내 것이다).
  - `word`: 비밀을 가리키는 단어 (password, token, PIN, login, webhook, 비밀번호, 토큰 등) 가 있다. 값이 있든 없든. 또는 로그인이 든 명령.
  - `env`: 드라이브나 홈 폴더 경로, 이 컴퓨터의 사용자 이름이나 컴퓨터 이름, 사설 IP 주소, 이메일 주소.
  - `secret`: 아는 비밀 형식. 어느 wiki 에도 쓰지 않고, `team held` 는 글 없이 개수만 센다.
  - `review`: 저장소가 공개이거나, 공개인지 아무도 모른다 (아래).
  - `conflict`: 나와 팀원이 page 의 같은 줄을 고쳤다. 팀 쪽이 남는다 (합치기 참고).

  `/claudentity:memory share <글>` 은 남은 줄을 내가 그 줄과 이유를 읽은 뒤 보낸다. 비밀 형식은 그래도 거절한다. page 이름과 `when:` 줄도 줄처럼 검사한다. 같은 검사가 나가는 모든 것에 적용된다: 사실, page, 출처 기록, 규칙과 soul 제안, 잊은 목록, `create`, `share`, `restore`. 커밋 메시지와 브랜치 이름은 정해진 말이며 사실의 글을 담지 않는다.
- **공개 저장소, 또는 공개인지 모를 때.** `--public` 이거나, `team.json` 이 팀이 비공개라고 하지 않거나, `gh` 가 저장소가 공개라고 하면, 아무것도 알아서 올라가지 않는다: 배운 줄은 내가 `share` 할 때까지 개인 메모에서 기다린다 (`review`). `share`, 팀 사실의 `restore`, 규칙 제안 전에는 세션이 이를 확인하고 먼저 묻는다. 기본 브랜치의 `team.json` 이 나중에 저장소가 공개라고 하게 되면, 다음 동기화가 알아서 올리기를 멈추고 사람이 있는 세션에 한 번 알린다. 그 파일이 다시 비공개라고 해도 알아서 다시 켜지지 않는다.
- **동기화.** hook 은 네트워크를 기다리지 않는다. 세션은 마지막으로 받은 것으로 시작하고, 세션 시작 때 (많아야 1분에 한 번), 그리고 추출이 팀 wiki 를 바꾸었거나 팀에 보낼 규칙 제안을 남겼을 때 백그라운드에서 동기화한다 (팀의 것을 아무것도 바꾸지 않은 추출은 동기화를 띄우지 않는다). `forget` 과 `undo` 는 바로 하나를 띄우고, `claudentity team sync` 는 지금 한다. 새로 온 팀 사실은 다른 세션에서 배운 사실처럼, 실행 중인 세션에 다음 프롬프트와 함께 들어간다. 받은 줄도 다른 줄처럼 인젝션과 비밀 검사를 거치며, 걸린 줄은 보이지 않는다. 동기화가 실패하면 (오프라인, 권한 없음) 아무것도 바뀌지 않는다. 보내지 못한 것은 다음 동기화에 간다. 마지막 동기화가 실패한 것인 동안 그 아이덴티티의 모든 세션에서 프롬프트 위 줄이 이유와 함께 알리고 (`team sync failing: Could not resolve host: ...`), 줄을 펼치면 저장소 URL 까지 전체 글이 보인다. 성공한 동기화 뒤에는 사라진다.
- **합치기.** 다른 사람이 먼저 push 했으면 받아서 합치고 다시 시도한다. 합치는 것은 git 이 아니라 claudentity 다: `memory.md` 는 줄의 집합이다 (어느 쪽에서 더한 줄이든 남고, 한쪽에서 지운 줄은 지워진다). 출처 기록은 키로, 잊은 목록은 태그로 합친다. page 는 줄 단위로 합치고, 코드 블록은 통째로 남거나, 지워지거나, 보류된다. 둘이 같은 page 줄을 고쳤으면 팀 쪽이 남고, 내 쪽은 충돌로 보류되어 개인 메모로 간다.
- **잊기, 되살리기, 되돌리기.** 누구나 팀 사실을 `forget` 할 수 있다. 다음 동기화와 함께 모든 컴퓨터의 팀 wiki 에서 빠지고, 팀의 잊은 목록에 올라 어느 팀원의 추출기도 다시 쓰지 않으며, 그 태그가 붙은 일지 줄도 지워진다. 출력이 그 뜻을 알려 준다: 그 글은 git 이력과 잊은 목록에 남아 팀원이 읽을 수 있다. 펼친 줄에서 팀 사실 옆의 ✕ 는 모든 팀원에게서 잊을지 먼저 묻고, 잊은 뒤 그 안내를 프롬프트 아래에 보여 준다. `undo` 는 다른 아이덴티티와 같이 내 가장 최근 학습이나 forget 을 되돌린다. `claudentity restore <글>` 은 남이 잊은 사실이나 내가 잊은 사실을 되살린다. 추출기도 세션이 틀렸다고 보여 준 팀 사실을 고치거나 지울 수 있다 (추출 한 번에 최대 3개 삭제). `me` 로 표시된 항목은 팀 사실을 고치거나 지우지 않는다: 새 표현은 개인 메모로 간다.
- **규칙과 soul 은 pull request 로.** 내가 말한 규칙은 바로 내 `rules.md` 에서 적용된다. 팀 프로젝트의 checkout 에서 말했고, 검사를 통과했고, 팀이 비공개면 팀에도 제안된다: `.claudentity/rules.md` 를 고치는 브랜치, 그리고 `gh` 가 있으면 pull request. `/claudentity:memory pin` 은 제안할지 묻고, `claudentity rules add|remove <글> --team` 은 바로 제안하며, `--again` 은 pull request 가 닫힌 변경을 한 번 더 제안한다. 연결된 아이덴티티의 `claudentity identity soul` 은 soul 을 제안한다. 세션은 팀의 규칙과 soul 을 원격의 기본 브랜치에서만 읽는다: 내 checkout 에서도, `claudentity` 브랜치에서도 읽지 않는다. merge 된 규칙은 팀원마다 다음 동기화 때 적용되고, 내가 제안한 규칙이면 팀의 규칙이 들어올 때 내 규칙의 같은 줄은 사라진다. 내가 제안한 삭제는 merge 되어야 적용되며, 그때까지는 나에게도 그 규칙이 적용된다. 승인은 기본 브랜치에 merge 할 수 있는 사람이 한다. git 서비스가 그 브랜치를 보호하지 않으면 승인은 약속일 뿐이고, `team create` 가 그렇게 알려 준다.
- **나가기.** `claudentity team leave <identity>` 는 연결을 끊고 여기 있는 팀 사실의 복사본을 지운다. 개인 메모는 남고, 올라가지 못한 줄은 개인 메모로 옮겨진다. `--keep` 은 팀의 사실과 규칙을 먼저 개인 메모로 복사한다. 저장소는 바뀌지 않는다: 공유한 것은 거기 남는다. `--into` 로 연결했던 아이덴티티는 원래 soul 을 되찾는다. 그 프로젝트는 다시 묻지 않으며, checkout 에서 `team join` 하면 다시 연결된다.
- **한계.**
  - 공유 전 검사는 아는 비밀 형식 (여러 서비스의 토큰, 개인 키, URL, 헤더, 명령에 든 비밀번호) 을 막고, 비밀을 가리키는 단어가 있는 줄을 남긴다. 둘 다 없는 비밀, 예컨대 "sudo 는 qwer1234!" 는 놓친다: 우리가 지어낸 그런 예 10개 중 10개를 놓쳤다 ([bench/memory/RESULTS.md](../bench/memory/RESULTS.md)). 추출기가 그런 줄을 `team` 으로 표시하면 공유된다.
  - 추출기가 `team` 과 `me` 를 얼마나 잘 가르는지는 우리가 쓴 벤치 사례 19개로 쟀다: 대부분 Sonnet 으로 여러 번 돌려 (2026-12-22) 직접 읽었고, 모든 줄이 제자리로 갔다 ([bench/memory/RESULTS.md](../bench/memory/RESULTS.md)). 우리가 지어낸 짧은 세션이라 실제 세션에서는 틀릴 수 있다: 내 컴퓨터에 남은 줄은 `claudentity team held` 가 보여 주고, 팀으로 간 줄은 `claudentity learned --json` 에 `"wiki": "team"` 으로 나온다.
  - 올라간 것은 저장소의 git 이력에 남는다. `forget` 은 팀 지식에서 사실을 빼지, 이력에서 빼지 않는다. 비밀이 올라갔다면 그 비밀의 값을 바꾸고, 이력은 직접 정리해야 한다.
  - 내 git `user.name` 이 공유한 것과 함께 남는다: 사실의 출처 기록과 claudentity 커밋의 작성자 이름으로.
  - VS Code 와 Desktop 에서는 연결하자고 묻지 않는다. `/claudentity:team join` 을 쓴다.

## 설정: `~/.claudentity/config.json`

없어도 된다. 있으면 적은 값만 기본값을 덮어쓴다. claudentity 는 파일을 `~/.claudentity` 에 둔다. 다른 폴더를 쓰려면 `~/.claude/settings.json` 의 `env` 에 `CLAUDENTITY_HOME` 을 넣는다.

```json
{
  "wiki_path": "~/.claudentity/wiki",
  "statusline": true,
  "icons": "emoji",
  "learn": {"model": "sonnet", "every_kb": 200, "first_kb": 50, "min_chars": 150, "daily_usd": 0,
            "enabled": true, "exclude": [], "journal_days": 90}
}
```

파일에 잘못이 있어도 (빠진 쉼표, UTF-8 이 아닌 글, `"daily_usd": "2 dollars"` 처럼 종류가 틀린 값) 설정이 조용히 사라지지 않는다. 그때는 어느 폴더를 제외했는지, 하루 상한이 얼마인지 알 수 없으므로 claudentity 는 **파일을 고칠 때까지 아무것도 배우지 않는다**. Claude Code 가 모든 세션의 시작에 어느 파일의 무엇이 틀렸는지 보여 주고 (`claudentity: ~/.claudentity/config.json is not valid JSON (Expecting ',' delimiter: line 4 column 5). ...`), 프롬프트 위 줄도 그동안 계속 알린다. 그때까지 세션이 한 말은 읽지 않는다. 파일이 맞게 되면 그 설정대로 읽으며, 제외한 폴더의 것은 절대 읽지 않는다. 그 사이 끝난 세션은 끊긴 세션처럼 따라잡는다: 최근 7일 안에 한 말만, 모델 호출은 한 시간에 많아야 3번. 그러니 잘못이 일주일 넘게 남아 있으면 그보다 전에 한 말은 잃는다. `claudentity learn pause`, `resume`, `exclude` 는 그런 파일을 바꾸지 않는다. 그동안 다른 설정은 기본값이고, 파일 전체를 읽을 수 없으면 `wiki_path` 도 그렇다. 빈 파일은 1분 넘게 비어 있으면 파일이 없는 것과 같다. 그 전에는 저장하는 중일 수 있으므로 아무것도 배우지 않고 아무 말도 하지 않으며, 다음 hook 이 다시 본다. `0` 이 없음을 뜻하는 `daily_usd`, `first_kb`, `min_chars`, `journal_days` 에서는 `null`, `false`, `""`, `-1` 도 `0` 으로 치고, `exclude` 의 빈 항목은 건너뛴다. 설정 이름을 잘못 쓴 것은 알아채지 못한다.

- `learn.model`: 세션을 읽고 사실을 제안하는 모델 (기본 `sonnet`. `opus`, `sonnet`, `haiku` 또는 전체 모델 id). memory bench 에서 haiku 는 sonnet 비용의 약 16분의 1 이고, 사실 11개 중 9개를 찾았다 (sonnet 10개, 정확도는 같다. [bench/memory/RESULTS.md](../bench/memory/RESULTS.md)).
- `learn.every_kb`: Stop hook 이 세션 도중에 추출하기까지 대화 (대화 기록의 user 와 assistant 줄, 도구 출력 포함) 가 늘어야 하는 KB (기본 `200`). `learn.first_kb` 는 세션의 첫 추출에 쓰는 같은 값 (기본 `50`, `0` 이면 `every_kb`). PreCompact 와 SessionEnd 는 항상 추출한다.
- `learn.min_chars`: 요약한 세션이 이보다 짧으면 모델을 부르지 않는다 (기본 `150`).
- `learn.daily_usd`: 오늘 추출 비용이 이만큼 되면 더 추출하지 않는다 (기본 `0`: 상한 없음).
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

`claudentity/bin/claudentity.py` 가 명령줄이다: `core.py` (경로, 상태, parser), `basic.py` (묶기와 hook), `identity.py` (아이덴티티와 wiki 명령), `learn.py` (학습의 명령), 그 부분들인 `transcripts.py` (세션이 한 일), `extractor.py` (추출), `learner.py` (모델 호출), `catchup.py`, `curator.py` (배운 것을 wiki 에 쓰는 유일한 곳), `journals.py`, `learnlog.py` (배운 것과 잊은 것), `undolog.py`, `forget.py`, `lookup.py` (recall 과 why), `bundles.py` (내보내기와 가져오기), `learnbase.py` (함께 쓰는 것), `team.py` (팀 아이덴티티의 sync), 그 부분들인 `teamgit.py` (git 과 팀 저장소), `teamfacts.py` (팀의 사실과 병합), `teamgate.py` (들어오고 나갈 수 있는 것), `teamstate.py` (이 기계에 있는 팀의 파일), `teamcmd.py` 와 `teamnotes.py` (팀 명령), `wiki.py`, `prov.py`, `recall.py`, 그리고 선택 기능인 `embed.py`, `setup_embed.py`. Python 3.8 이상, 표준 라이브러리만 쓴다.
