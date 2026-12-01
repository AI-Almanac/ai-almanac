#!/usr/bin/env python3
"""Antigravity PostToolUse hook: auto-format edited Python and frontend files."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WEB_EXTS = {".ts", ".js", ".svelte", ".css", ".json", ".md", ".html"}


def done() -> int:
    print("{}")
    return 0


def run_quiet(cmd: list[str], env: dict[str, str] | None = None) -> None:
    subprocess.run(
        cmd,
        cwd=PROJECT_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=25,
        check=False,
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if payload.get("error"):
            return done()
        tool_call = payload.get("toolCall") or {}
        args = tool_call.get("args") or {}
        raw_path = args.get("Path") or args.get("path") or args.get("file_path") or ""
    except Exception:
        return done()

    if not raw_path:
        return done()

    target = Path(raw_path)
    if not target.is_absolute():
        cwd = Path(payload.get("cwd") or PROJECT_ROOT)
        target = (cwd / target).resolve()
    else:
        target = target.resolve()

    if not target.is_file():
        return done()

    try:
        rel = target.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return done()

    ext = target.suffix
    if ext == ".py" and rel.startswith(("src/", "tests/", "modal/", "scripts/", "evals/", "packages/")):
        dev_ruff = PROJECT_ROOT / ".pixi" / "envs" / "dev" / "bin" / "ruff"
        if dev_ruff.exists():
            run_quiet([str(dev_ruff), "format", rel])
        elif shutil.which("ruff"):
            run_quiet(["ruff", "format", rel])
    elif rel.startswith("web/") and ext in WEB_EXTS and ".gen." not in rel:
        prettier = PROJECT_ROOT / "web" / "node_modules" / ".bin" / "prettier"
        if prettier.exists():
            env = os.environ.copy()
            pixi_bin = PROJECT_ROOT / ".pixi" / "envs" / "default" / "bin"
            if pixi_bin.exists():
                env["PATH"] = f"{pixi_bin}:{env.get('PATH', '')}"
            run_quiet([str(prettier), "--write", rel], env=env)

    return done()


if __name__ == "__main__":
    sys.exit(main())
