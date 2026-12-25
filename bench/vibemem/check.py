"""The evaluator check: for each target the reference patch must pass, and an empty patch must fail.

The benchmark's evaluator refuses an empty patch before it runs a test ("missing patch/test_patch", scored as not
resolved), which proves nothing about the tests. So a third patch is tried, `noop`: it adds one text file, the tests do run, and
they must fail.   python check.py <VibeMemBench folder> <test.parquet> <work folder> <id>..."""
import concurrent.futures as cf
import json
import os
import subprocess
import sys

NOOP = "diff --git a/VMB_NOOP.txt b/VMB_NOOP.txt\nnew file mode 100644\n--- /dev/null\n+++ b/VMB_NOOP.txt\n@@ -0,0 +1 @@\n+noop\n"


def specs(parquet):
    import pyarrow.parquet as pq  # here, so the tests need no package
    return dict((r["instance_id"], r) for r in pq.read_table(parquet).to_pylist())


def evaluate(bench, spec, patch, folder):
    """The vendored evaluator on one patch, called as run_eval.py calls it: (resolved, report item)."""
    os.makedirs(folder, exist_ok=True)
    src, rep = os.path.join(folder, "eval_input.json"), os.path.join(folder, "eval_report.json")
    with open(src, "w", encoding="utf-8") as f:
        json.dump([dict(spec, patch=patch)], f, default=str)
    if os.path.exists(rep):
        os.remove(rep)
    p = subprocess.run([sys.executable, os.path.join(bench, "scripts", "vendor", "eval.py"), "--json", src, "--max-workers", "1",
                        "--report-json", rep], cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
    os.remove(src)  # it holds the reference tests
    item = json.load(open(rep, encoding="utf-8"))["items"][0] if os.path.exists(rep) else {"error": p.stdout.decode()[-300:]}
    return p.returncode == 0 and bool(item.get("passed_match")) and not item.get("error"), item


def main(bench, parquet, work, ids):
    table = specs(parquet)
    jobs = [(i, k) for i in ids for k in ("reference", "empty", "noop")]

    def one(job):
        i, kind = job
        patch = {"reference": table[i]["patch"], "empty": "", "noop": NOOP}[kind]
        ok, item = evaluate(bench, table[i], patch, os.path.join(work, "check", i, kind))
        return {"id": i, "patch": kind, "resolved": ok, "error": item.get("error") or None,
                "fail_to_pass_passed": len(item.get("from_fail_to_pass") or []), "fail_to_pass": len(table[i]["FAIL_TO_PASS"]),
                "pass_to_pass_failed": len(item.get("failed_from_pass_to_pass") or []), "pass_to_pass": len(table[i]["PASS_TO_PASS"])}
    with cf.ThreadPoolExecutor(3) as ex:
        rows = list(ex.map(one, jobs))
    for r in rows:
        print(json.dumps(r))
    return 0 if all(r["resolved"] == (r["patch"] == "reference") for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main(os.path.abspath(sys.argv[1]), sys.argv[2], os.path.abspath(sys.argv[3]), sys.argv[4:]))
