<p align="center">
  <img src="docs/assets/logo.svg" alt="claudentity" width="120">
</p>

<h1 align="center">claudentity</h1>

<p align="center">
  <b>Give your Claude an identity.</b><br>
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
  <b>English</b> | <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <img src="docs/assets/hero.svg" alt="Two new sessions run the tests: without memory it fails and you explain again; with claudentity it starts the database first and passes" width="100%">
</p>

You've explained the same thing to Claude five times: which command runs the tests, which folder not to touch, why the build needs that one flag. **claudentity gives Claude a memory for each topic, called an identity, and runs it by itself.**

## 🪪 How it works

<p align="center">
  <img src="docs/assets/identities.svg" alt="Three prompts, each routed to the identity whose topic fits: backend, frontend, infra, each with its own memory" width="100%">
</p>

An identity is the memory of one topic, such as `backend`, `frontend` or `infra`: what it is for, your rules for it, and what it has learned. You never have to manage it:

1. **Picked for you.** From what you ask, not from the folder you are in, the session picks the identity whose topic fits, and tells you which in one line.
2. **Loaded for you.** The session starts with that identity's rules and what it knows, and pulls in the lines that fit your first prompt.
3. **Learned for you.** As you work, one short model call keeps what the next session should know: commands, conventions, traps, your corrections. It goes into that identity's memory. Even your first identity is created for you.

## ✨ Why it feels different

- 🗂️ **Memory by topic, not by folder.** Each session carries what its topic needs. The `backend` identity follows you into any repository; frontend work does not wade through backend notes.
- 📌 **Your rules always hold.** Say *"never push to main"* and every session of that identity is shown that rule.
- 📄 **Plain markdown you own.** It all lives in `~/.claudentity`: read it, edit it, keep it in git. No database, no server, no daemon.

## 📊 Does it work?

We hid a trap in each of five projects (for example, a test that needs an environment variable) and ran 15 sessions with memory and 15 without:

|  | Without memory | With claudentity |
|---|:---:|:---:|
| Fell into the trap | 7 | **0** |
| Tasks passed | 11 / 15 | **15 / 15** |

On public benchmarks it keeps **0.99** of a mentor's latest coding rules ([MemoryCode](https://arxiv.org/abs/2502.13791)) and finds the right past turns at recall@10 **0.65** on LOCOMO (claude-mem publishes 0.56). [All results →](docs/reference.md#does-it-help)

## 🚀 Quick start

```
claude plugin marketplace add kjoonha/claudentity
claude plugin install claudentity@claudentity
```

That's it. Work as you always do. When it learns something, the line above your prompt says so: `✦ backend · learned 3 today`.

<sub>Needs Claude Code 2.1.322+, Python 3.8+ (standard library only) and git.</sub>

## 🎛️ When you want control

| You want to | Type |
|---|---|
| See what it knows | `/claudentity:memory` |
| Search it, past sessions included | `/claudentity:memory search <words>` |
| Add a rule | `/claudentity:memory pin <rule>` |
| Remove a wrong fact | `/claudentity:memory forget <text>` |
| Share an identity with your team | `/claudentity:team create <identity>` |
| Give the identity to Codex or Cursor | `claudentity identity export <identity> --agents-md -o AGENTS.md` |

[Every command →](docs/reference.md#control-it)

## 👥 Team identities

A team can share one identity through the project's git repository. What one person's sessions learn about the project, every teammate's next session knows, with nobody typing a command. The team's rules change only by pull request. Your own notes stay on your machine.

It is opt-in, per project. One person runs `/claudentity:team create <identity>` in a checkout: it shows which facts would go and why the others stay, asks whether the repository is private when it cannot tell, and proposes the file `.claudentity/team.json` as a pull request. Once that is merged, a teammate who opens the project in the terminal is asked once whether to join (in VS Code and Desktop: `/claudentity:team join`). Nobody is linked without saying yes.

[What goes to the team, what stays, and the limits →](docs/memory.md#team-identities)

## 📖 Learn more

- [Reference](docs/reference.md): every command, the benchmarks, and claudentity vs claude-mem
- [How it works](docs/memory.md): settings, search in your language, offline install

🔒 Everything stays on your machine, except what a team identity you linked learns: that goes to the team's repository. Learning uses your own Claude account, and costs about one to seven cents each time it reads a part of a session (six long working sessions cost $0.20 to $0.90 each, before that became some 40% cheaper). It has no daily limit unless you [set one](docs/memory.md#settings-claudentityconfigjson). Passwords, tokens and keys in the forms it knows are blanked before the learner sees them.
