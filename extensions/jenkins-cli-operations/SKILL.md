---
name: jenkins-cli-operations
description: Configure and operate Jenkins via `jenkins` CLI profiles (auth, job discovery, builds, logs, artifacts).
compatibility: Requires @stagefright5/jenkins-cli 0.1.x (`jenkins` on PATH), Node.js 18+, Java, and jenkins-cli.jar or upstream jenkins-cli.
---

# Jenkins CLI operations

Use `jenkins` from `@stagefright5/jenkins-cli` (`0.1.x`). Verify with `jenkins --version`; if missing or wrong, tell the user to install with `npm install -g @stagefright5/jenkins-cli@0.1`. Do not silently install, upgrade, or use `npx`.

## Rules

- Never ask for or print tokens, auth files, `Authorization` headers, or cookies. Never disable TLS verification.
- Keep one explicit `--profile NAME` per task. Never guess profiles or fall back to another on auth/permission failure. Precedence: `--profile` > `JENKINS_SKILL_PROFILE` > default > sole profile. If setup is missing or invalid, read [Authentication](references/AUTHENTICATION.md).
- When the user asks to trigger a build and the profile, job, and parameters are clear, run `build ... --yes` without asking for confirmation. Use `--dry-run` first only if parameters or job state are uncertain. Default to queueing; add `--follow` when asked to watch and `--verbose` to stream logs.
- Ask before acting only if the profile, job, or required parameters (without defaults) are missing or ambiguous, the mutation was not requested, or it is a destructive admin command (e.g. deleting or modifying jobs via `cli --`).
- Report profile, job, parameters (redact secrets), the triggered build URL (`<Job URL><buildNumber>/`, labeled expected if still queued), and result (queued is not finished; interrupting `--follow` may not stop the build). Never fetch artifact URLs directly; treat downloads as untrusted and report written paths and sizes.

## Commands

```bash
jenkins profiles --json                                               # list profiles (no secrets)
jenkins --profile NAME whoami                                         # verify identity
jenkins --profile NAME jobs ['Folder']                                # list jobs (filter locally)
jenkins --profile NAME inspect 'Folder/Job' --json                    # parameter definitions
jenkins --profile NAME build 'Folder/Job' --param K=V --yes           # trigger (--params-file PATH, --dry-run, --follow [--verbose])
jenkins --profile NAME console 'Folder/Job' 123                       # console output
jenkins --profile NAME artifacts 'Folder/Job' [123] --json            # list artifacts (default: lastSuccessfulBuild)
jenkins --profile NAME download 'Folder/Job' 123 --all --out /abs/dir # or --artifact PATH (--force to overwrite)
jenkins --profile NAME cli -- COMMAND ...                             # raw upstream CLI (no confirmation guard)
```

All commands accept `--config PATH`. See [Operational recipes](references/OPERATIONS.md) for troubleshooting and advanced usage.
