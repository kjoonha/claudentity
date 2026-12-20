"""A stand-in for GitHub's `gh` in the tests: FAKE_GH_DIR/scenario.json says what it does ({"visibility", "pr": the URL that
`pr create` prints}); without one nobody is logged in. Each call is added to calls.log."""
import json
import os
import sys

folder, args = os.environ["FAKE_GH_DIR"], sys.argv[1:]
with open(os.path.join(folder, "calls.log"), "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "prompts_off": os.environ.get("GH_PROMPT_DISABLED")}) + "\n")
try:
    with open(os.path.join(folder, "scenario.json"), encoding="utf-8") as f:
        scenario = json.load(f)
except IOError:
    sys.exit("To get started with GitHub CLI, please run:  gh auth login")
if args[:2] == ["repo", "view"] and scenario.get("visibility"):
    print(json.dumps({"visibility": scenario["visibility"]}))
elif args[:2] == ["pr", "create"] and scenario.get("pr"):
    print("\nCreating pull request\n" + scenario["pr"])
else:
    sys.exit("gh: no")
