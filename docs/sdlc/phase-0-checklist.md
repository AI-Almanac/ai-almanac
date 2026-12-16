# Phase 0 — one-time repo settings checklist

The Phase 0 PR adds everything that lives in the repo (Dependabot config,
CodeQL workflow, format gates, SHA-pinned actions). The items below are
GitHub *settings* and need a repo admin in the UI or `gh` CLI. ~10 minutes.

## 1. Secret scanning + push protection

Settings → Security → Code security → "Secret scanning": enable
**Secret scanning** and **Push protection**.

```bash
gh api -X PATCH repos/AI-Almanac/ai-almanac \
  -f 'security_and_analysis[secret_scanning][status]=enabled' \
  -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled'
```

## 2. Dependabot alerts + security updates

Settings → Security → Code security: enable **Dependabot alerts** and
**Dependabot security updates**. (Version updates come from the committed
`.github/dependabot.yml` automatically.)

```bash
gh api -X PUT repos/AI-Almanac/ai-almanac/vulnerability-alerts
gh api -X PUT repos/AI-Almanac/ai-almanac/automated-security-fixes
```

## 3. CodeQL

Nothing to enable: the committed `.github/workflows/codeql.yml` is an
*advanced setup*. Do **not** also turn on "default setup" under Code
security → Code scanning (the two conflict). Findings appear under
Security → Code scanning after the first run on `develop`.

## 4. Branch rulesets

For an existing deployment, follow the [staged review rollout](review-rollout.md).
The JSON files in `docs/sdlc/rulesets/` describe target checks. Importing
them into a live repository can lose bypasses or require undeployed checks.
Inspect both effective rules and classic protection before changing either.


## 5. Blame hygiene (local, each clone)

The one-time reformat commit is listed in `.git-blame-ignore-revs`.
GitHub's blame view respects it automatically; locally run:

```bash
git config blame.ignoreRevsFile .git-blame-ignore-revs
```
