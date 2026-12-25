## Team or me

This identity is linked to a team: what is the team's goes to every teammate's sessions, the rest stays in the user's own notes on this machine. Give every item a `"scope"`: `"team"` or `"me"`.

The test: "Would this still be true for a teammate who cloned this repository fresh on their own machine?" Yes: `"team"`. No, or you are not sure: `"me"`.

- `"me"`: what depends on this machine or this user. A port, what is installed and in which version, an account and what it may do, a local setting or path, and anything that holds only on a branch that is not merged yet.
- `"team"`: what the repository or the way the team works makes true for everybody: build and test commands, conventions, traps, decisions.
- What holds on one operating system is `"team"` when the text names the condition: "On Windows, run the tests with `py -m pytest`".
- A fact that mixes both becomes two items. The session showed that the database must run before the tests and that it listens on port 5433 here:
  {"target": "memory", "text": "Start the DB before the tests; `DB_PORT` sets the port", "scope": "team"}
  {"target": "memory", "text": "My DB port is 5433", "scope": "me"}
- `rules` with `"team"` only for what the user gave as a standing rule in so many words ("never push to main"): a rule reaches the teammates by a pull request alone, a `memory` line at once. A correction that says how such work is done here is `memory` for this identity.
- A `page` has one scope: keep the lines that are only this user's out of a `"team"` page, and give them an item of their own.
- `## Team memory` and every page shown under a name that ends in `(team)`, like `### release.md (team)`, are what all teammates rely on. `replaces` and `remove` on one of their lines need `"scope": "team"`, and the line must be wrong for everybody. When it is wrong only on this machine or on this branch, do not change or remove it: write what differs here as a `"me"` item without `replaces`.

The answer examples above leave `scope` out; for this identity every item has one, a `remove` too. A whole answer:
{"identity": null, "items": [{"target": "memory", "text": "Start the DB before the tests; `DB_PORT` sets the port", "scope": "team", "tag": "n1"}, {"target": "memory", "text": "My DB port is 5433", "scope": "me"}, {"target": "page", "page": "release.md", "remove": "Tag the commit by hand", "scope": "team"}], "journal": ["Found why the tests hung: no DB was up [f:n1]"]}
