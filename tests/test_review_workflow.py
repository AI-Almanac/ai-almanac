"""Execute the workflow's policy and final check locally with a fake GitHub API."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/claude-review.yml").read_text())
JOBS = WORKFLOW["jobs"]
HEAD = "a" * 40


def run_step(job, tmp_path, **values):
    script = JOBS[job]["steps"][0]["run"]
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", script],
        cwd=tmp_path,
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
            "PR": "12",
            "HEAD_SHA": HEAD,
            "GITHUB_REPOSITORY": "org/repo",
            **values,
        },
        check=False,
    ).returncode


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq not installed")
@pytest.mark.parametrize(
    ("base", "branch", "repo", "actor", "draft", "decision"),
    [
        ("develop", "work", "org/repo", "author", False, "review"),
        ("develop", "work", "org/repo", "author", True, "draft"),
        ("develop", "work", "org/fork", "author", False, "fork"),
        ("develop", "work", "org/repo", "dependabot[bot]", False, "dependabot"),
        ("develop", "bot-edit", "org/repo", "author", False, "dependabot"),
        ("develop", "bot-push", "org/repo", "author", False, "review"),
        ("develop", "work", "org/repo", "github-actions[bot]", False, "review"),
        ("develop", "work", "org/repo", "claude[bot]", False, "review"),
        ("main", "develop", "org/repo", "author", False, "promotion"),
        ("main", "fix", "org/repo", "author", False, "review"),
    ],
)
def test_policy(tmp_path, base, branch, repo, actor, draft, decision):
    pr = {
        "base": {"ref": base, "sha": "b" * 40},
        "head": {"ref": branch, "sha": HEAD, "repo": {"full_name": repo}},
        "draft": draft,
        "state": "open",
        "user": {"login": "dependabot[bot]" if branch.startswith("bot-") else actor},
    }
    (tmp_path / "pull").write_text(json.dumps(pr))
    gh = tmp_path / "gh"
    commit_author = "dependabot[bot]" if branch == "bot-edit" else actor
    gh.write_text(f"""#!/bin/sh
case "$2" in
  */commits/*) echo '{commit_author}' ;;
  *) cat pull ;;
esac
""")
    gh.chmod(0o755)
    assert run_step("policy", tmp_path, GITHUB_ACTOR=actor) == 0
    result = dict(line.split("=", 1) for line in (tmp_path / "output").read_text().splitlines())
    assert result["decision"] == decision
    assert json.loads(result["roles"]) == (
        ["general", "frontend", "security"] if base == "develop" else ["security"]
    )
    assert run_step("policy", tmp_path, HEAD_SHA="c" * 40, GITHUB_ACTOR=actor) != 0


@pytest.mark.parametrize(
    ("policy", "decision", "result", "success"),
    [
        ("success", "review", "success", True),
        ("success", "review", "skipped", False),
        ("success", "review", "cancelled", False),
        ("success", "review", "failure", False),
        ("failure", "fork", "skipped", False),
        ("success", "", "skipped", False),
        ("success", "fork", "skipped", True),
        ("success", "dependabot", "skipped", True),
        ("success", "draft", "skipped", True),
    ],
)
def test_completion(tmp_path, policy, decision, result, success):
    assert JOBS["review-complete"]["if"] == "always()"
    code = run_step("review-complete", tmp_path, POLICY=policy, DECISION=decision, RESULT=result)
    assert (code == 0) is success
