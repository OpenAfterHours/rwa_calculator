"""Find successful checks on an identical push tree for a same-repository pull request."""

import json
import os
import subprocess
from pathlib import Path


def main() -> None:
    head = os.environ["PR_HEAD_SHA"]
    repository = os.environ["GITHUB_REPOSITORY"]
    # checkout fetches both parents of GitHub's proposed merge. If the base changed
    # a single file, the pull request must run against that new combined tree.
    try:
        trees = subprocess.check_output(
            ["git", "rev-parse", "HEAD^{tree}", head + "^{tree}"], text=True
        ).splitlines()
        if len(trees) != 2 or trees[0] != trees[1]:
            return
        runs = api(
            f"repos/{repository}/actions/workflows/ci.yml/runs"
            f"?event=push&status=success&head_sha={head}&per_page=5"
        )["workflow_runs"]
        for run in runs:
            if (
                run["event"] != "push"
                or run["conclusion"] != "success"
                or run["head_sha"] != head
                or run["head_branch"] != os.environ["PR_HEAD_REF"]
                or run["head_repository"]["full_name"] != repository
            ):
                continue
            run_path = f"repos/{repository}/actions/runs/{run['id']}"
            jobs = api(f"{run_path}/jobs?per_page=100")["jobs"]
            successful = {job["name"] for job in jobs if job["conclusion"] == "success"}
            if "Tests" not in successful or "Benchmarks" not in successful:
                continue
            artifacts = api(f"{run_path}/artifacts?name=benchmark-results")["artifacts"]
            if not any(a["name"] == "benchmark-results" and not a["expired"] for a in artifacts):
                continue
            with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
                print(f"run_id={int(run['id'])}", file=out)
            print(f"Successful Tests and Benchmarks on the identical tree: {run['html_url']}")
            return
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        # Optional reuse must never suppress independent checks when Actions data
        # expires or cannot be read. An empty output runs the entire matrix.
        print(f"Push evidence unavailable ({type(error).__name__}); running the checks.")


def api(path: str) -> dict:
    return json.loads(subprocess.check_output(["gh", "api", path], text=True, timeout=15))


if __name__ == "__main__":
    main()
