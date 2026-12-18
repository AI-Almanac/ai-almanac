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
            "METADATA_ONLY": "false",
            "GITHUB_REPOSITORY": "org/repo",
            **values,
        },
        check=False,
    ).returncode


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq not installed")
@pytest.mark.parametrize(
    ("size", "floor", "first", "followup"),
    [(2, 50, 50, 40), (74, 30, 84, 84), (95, 50, 100, 100), (300, 40, 100, 100)],
)
def test_review_budget_tracks_the_current_pass(tmp_path, size, floor, first, followup):
    job = JOBS["review"]
    steps = {step["id"]: step for step in job["steps"] if "id" in step}
    folder = tmp_path / ".pr-review"
    folder.mkdir()
    output = tmp_path / "output"
    node = tmp_path / "node"
    node.write_text("#!/bin/sh\nexit 0\n")
    node.chmod(0o755)
    for step, action, count, expected in [
        ("budget", "first", size, first),
        ("coverage", "second", size, followup),
        ("coverage", "second", 1, 40),
    ]:
        (folder / "scope.json").write_text(json.dumps({"files": list(range(count))}))
        subprocess.run(
            ["bash", "-eo", "pipefail", "-c", steps[step]["run"]],
            cwd=tmp_path,
            env={
                "PATH": f"{tmp_path}:{os.environ['PATH']}",
                "GITHUB_OUTPUT": str(output),
                "TURN_LIMIT": job["env"]["TURN_LIMIT"],
                "FLOOR": str(floor),
            },
            check=True,
        )
        result = dict(line.split("=", 1) for line in output.read_text().splitlines())
        assert result == {"turns": str(expected), "files": str(count)}
        output.write_text("")
        args = steps[action]["with"]["claude_args"]
        assert "--max-turns ${{ steps." + step + ".outputs.turns }}" in args


def test_cosmetic_edit_leaves_source_review_and_completion_check_alone(tmp_path):
    assert run_step("policy", tmp_path, METADATA_ONLY="true") == 0
    assert (tmp_path / "output").read_text().strip() == "decision=metadata"
    condition = JOBS["policy"]["steps"][0]["env"]["METADATA_ONLY"]
    assert "github.event.action == 'edited' && !github.event.changes.base" in condition
    assert condition[3:-3] in WORKFLOW["concurrency"]["group"]
    assert (
        "needs.policy.outputs.decision == 'metadata' && 'review-metadata'"
        in JOBS["review-complete"]["name"]
    )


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
        ("success", "metadata", "skipped", True),
    ],
)
def test_completion(tmp_path, policy, decision, result, success):
    assert JOBS["review-complete"]["if"] == "always()"
    code = run_step("review-complete", tmp_path, POLICY=policy, DECISION=decision, RESULT=result)
    assert (code == 0) is success


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("jq", "sha256sum", "node")),
    reason="requires the review runner tools",
)
def test_bootstrap_only_executes_pinned_helpers_when_target_predates_validator(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    def commit():
        git("add", "scripts", "REVIEW.md")
        git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "test",
        )
        return git("rev-parse", "HEAD")

    def prepare(base):
        script = next(step["run"] for step in JOBS["review"]["steps"] if step.get("id") == "inputs")
        return subprocess.run(
            ["bash", "-c", script],
            cwd=tmp_path,
            env={
                "PATH": f"{tmp_path}:{os.environ['PATH']}",
                "BASE_SHA": base,
                "HEAD_SHA": git("rev-parse", "HEAD"),
                "ROLE": "general",
                "PR": "123",
                "GITHUB_REPOSITORY": "org/repo",
                "GITHUB_OUTPUT": str(tmp_path / "output"),
                "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
                "RUNNER_TEMP": str(tmp_path),
            },
            check=False,
        ).returncode

    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    git("init", "-q")
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "REVIEW.md", tmp_path)
    original = commit()
    for name in ("review.mjs", "prepare-review-inputs.sh"):
        shutil.copy(ROOT / "scripts" / name, tmp_path / "scripts")
    trusted = commit()
    assert prepare(original) == 0
    (tmp_path / ".pr-review").rename(tmp_path / "first-pass")
    (tmp_path / "scripts/prepare-review-inputs.sh").write_text("touch untrusted\n")
    commit()
    assert prepare(original) != 0
    assert prepare(trusted) == 0
    assert not (tmp_path / "untrusted").exists()
