#!/usr/bin/env python3
"""Antigravity PreToolUse hook: block reads of secrets and writes to generated/tool-owned files."""

import fnmatch
import json
import os
import sys

HOME = os.path.expanduser("~").replace("\\", "/").rstrip("/")

SECRET_FILES = [
    (".env", "local secrets file; manage outside the agent"),
    ("web/.env", "local secrets file; manage outside the agent"),
    ("*service-account*.json", "credential file"),
    ("*.pem", "credential file"),
    ("*.tfstate", "OpenTofu state is remote (GCS); never read or hand-edit state"),
    ("*.tfstate.*", "OpenTofu state is remote (GCS); never read or hand-edit state"),
    ("terraform/terraform.tfvars", "secret-bearing OpenTofu variables file"),
    ("terraform/backend.hcl", "OpenTofu backend config file"),
]

SECRET_HOME_DIRS = [
    f"{HOME}/.config/gcloud/",
    f"{HOME}/.aws/",
    f"{HOME}/.ssh/",
]

WRITE_ONLY_PROTECTED = [
    ("web/src/lib/api-types.gen.ts", "generated file; run `pixi run generate-api-types` instead"),
    ("pixi.lock", "tool-owned lockfile; use `pixi add` or `pixi update`"),
    ("uv.lock", "tool-owned lockfile"),
    ("web/package-lock.json", "tool-owned lockfile; run `npm` from `web/`"),
]


def matches_pattern(norm_path: str, pattern: str) -> bool:
    if "/" in pattern:
        return norm_path == pattern or norm_path.endswith("/" + pattern)
    return fnmatch.fnmatch(norm_path.rsplit("/", 1)[-1], pattern)


def allow() -> int:
    print(json.dumps({"decision": "allow"}))
    return 0


def deny(path: str, reason: str) -> int:
    print(json.dumps({"decision": "deny", "reason": f"Blocked access to {path}: {reason}."}))
    return 0


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        tool_call = payload.get("toolCall") or {}
        tool_name = tool_call.get("name") or ""
        args = tool_call.get("args") or {}
        raw_path = args.get("Path") or args.get("path") or args.get("file_path") or ""
    except Exception:
        return allow()

    if not raw_path:
        return allow()

    expanded = os.path.expanduser(str(raw_path))
    cwd = payload.get("cwd") or os.getcwd()
    if not os.path.isabs(expanded):
        expanded = os.path.abspath(os.path.join(cwd, expanded))
    norm = os.path.normpath(expanded).replace("\\", "/")

    for secret_dir in SECRET_HOME_DIRS:
        if norm.startswith(secret_dir) or norm == secret_dir.rstrip("/"):
            return deny(raw_path, "protected user credentials directory")

    for pattern, reason in SECRET_FILES:
        if matches_pattern(norm, pattern):
            return deny(raw_path, reason)

    if tool_name in ("edit_file", "write_file"):
        for pattern, reason in WRITE_ONLY_PROTECTED:
            if matches_pattern(norm, pattern):
                return deny(raw_path, reason)

    return allow()


if __name__ == "__main__":
    sys.exit(main())
