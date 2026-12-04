# Operational recipes and troubleshooting

Use the installed `jenkins` command from `@stagefright5/jenkins-cli` version `0.1.x`. Use the same explicit profile for the whole operation.

## Read-only discovery

```bash
jenkins profiles --json
jenkins --profile reader whoami
jenkins --profile reader jobs
jenkins --profile reader jobs 'Folder Name'
jenkins --profile reader inspect 'Folder/Job' --json
jenkins --profile reader console 'Folder/Job' 123
jenkins --profile reader artifacts 'Folder/Job' 123 --json
jenkins --profile reader cli -- help build
```

Job names are full names with `/` between folders. Discover multibranch names rather than guessing encoding. Filter large job lists locally, for example `... jobs | grep -i 'search-term'`. Use `Select-String` in PowerShell.

`profiles` lists names, URLs, provider types, configured keychain user IDs, the configured default, and the environment selection. It does not read credentials or probe Jenkins. Use `whoami` to verify the actual authenticated identity, especially for file/env providers.

## Build artifacts

```bash
jenkins --profile reader artifacts 'Folder/Job'            # lastSuccessfulBuild
jenkins --profile reader artifacts 'Folder/Job' 123 --json
jenkins --profile reader download 'Folder/Job' 123 --all --out /abs/dir
jenkins --profile reader download 'Folder/Job' 123 \
  --artifact dist/app.zip --artifact reports/junit.xml --out /abs/dir --json
```

Both commands are read-only REST calls that resolve the profile credential in-process; never fetch artifact URLs with your own HTTP client. `BUILD` is a number or a permalink such as `lastSuccessfulBuild`, `lastStableBuild`, or `lastBuild`. `--artifact` takes a `relativePath` exactly as `artifacts` lists it.

`download` validates every destination before writing. It rejects absolute paths, `..` segments, backslashes, and symlinked directories that leave `--out`, whether the path came from the command line or from Jenkins. It refuses to replace existing files unless `--force` is given. Each file streams to a temporary file in its destination directory and is renamed after its size matches `Content-Length`. The output lists each final path and byte count.

Redirects are followed only within the profile's controller origin. A redirect to another host fails rather than sending, or dropping, credentials. Artifact managers that redirect to external storage, such as S3 presigned URLs, are therefore unsupported. Treat downloaded files as untrusted data: store them in a new, empty directory and do not execute them.

## Validate and run builds

```bash
jenkins --profile builder build 'Folder/Job' \
  --param BRANCH=main --follow --dry-run
```

`--dry-run` inspects the job and validates declared parameter names without queueing. Use it when parameter names or job state are uncertain; a prior `inspect` is needed only when discovering parameters. `--yes` has no effect alongside `--dry-run`.

When the user explicitly asked to trigger the build and the profile, job, and parameters are clear, execute directly with `--yes` without stopping to re-confirm:

```bash
jenkins --profile builder build 'Folder/Job' \
  --param BRANCH=main --follow --yes
```

Only pause to confirm before running `--yes` if the profile, job, or required parameters are ambiguous, or if you are initiating an unrequested mutation.

Without `--yes`, the helper requires an interactive typed confirmation and refuses non-interactive execution.

| Options              | Behavior                                                  |
| -------------------- | --------------------------------------------------------- |
| None (default)       | Queue and return; not evidence of completed build success |
| `--follow`           | Follow the final Jenkins result                           |
| `--follow --verbose` | Follow and stream console output                          |

`--verbose` requires `--follow`. Default to queueing and returning unless the user asks to wait/watch/follow or stream logs; do not stop to ask which mode they want. Follow uses Jenkins CLI `build -f`; interrupting the local process does not necessarily abort the server-side build. Never change the profile or its credential reference between validation and execution.

## Parameter files

`--params-file PATH` takes a JSON object of string, number, or boolean values:

```json
{ "BRANCH": "main", "RUN_TESTS": true, "RETRY_COUNT": 0 }
```

Repeated `--param NAME=VALUE` entries override matching file values. Omitted parameters use Jenkins defaults. Protect files containing internal values with `chmod 600` on Linux/macOS or restricted ACLs on Windows. Do not place secrets directly in command-line arguments.

## Advanced CLI and compatibility

```bash
jenkins --profile NAME cli -- help COMMAND
jenkins --profile NAME cli -- COMMAND ARGUMENTS
```

Pass-through does not classify or block mutations. Check command behavior and confirm before unrequested, ambiguous, or destructive/administrative mutations. The convenience interface rejects unknown commands instead of silently forwarding them. Wrapper options go before `--`; upstream options after it are preserved.

Legacy pass-through remains available, with optional `--profile NAME`. Replace old skill-relative helper paths with these public commands:

```bash
jenkins -- who-am-i
jenkins inspect 'Folder/Job' --json
jenkins build 'Folder/Job' --dry-run
jenkins configure --help
```

All helpers support `--config PATH`. Existing single-connection files resolve as profile `default`; see [Authentication](AUTHENTICATION.md) for migration and rollback.

## Troubleshooting

- If a profile is unknown or ambiguous, run `profiles --json` and select the exact name. An invalid explicit or environment selection does not fall back to the default.
- If the WebSocket handshake fails, the proxy may not allow upgrades. With user agreement, replace that profile using all its existing settings and `--transport http --replace`. Preserve its credential reference and the other profiles.
- If HTTP transport fails, try WebSocket. Some proxies reject the duplex HTTP endpoint.
- For a 401, check the exact Jenkins user ID, token ownership, expiry or revocation, and the selected provider reference. Do not try other profiles automatically.
- For a 403, check whether the user has `Overall/Read`, `Job/Read`, and `Job/Build`. Request minimum permissions. Do not switch to a privileged identity without asking.
- If Jenkins cannot find a job, check its folder, case, spaces, multibranch encoding, and visibility under the selected identity.
- If a parameter is unknown, inspect again. Jenkinsfile refreshes can change definitions.
- If `artifacts` returns 404, check the build number and job name; `lastSuccessfulBuild` does not exist until a build succeeds. Artifacts may also have been discarded by the job's retention policy.
- If keychain access fails, verify the selected service label and account without displaying the token. On Linux, verify an unlocked Secret Service session. On Windows, verify that `CredentialManager` is available and each account has its own target label.
- If configuration is locked, verify no writer is active before removing a stale `.lock` file.

## Reporting results

Report the triggered build URL using the Jenkins-returned `Job URL` plus the build number (`<Job URL><N>/`, labeled expected if still queued); never guess encoded job paths. Report `SUCCESS`, `UNSTABLE`, `FAILURE`, or `ABORTED` as returned. Separate local process interruption from Jenkins status; CLI follow may return 125 on interruption while the server-side build continues. Separate test/build failures from non-fatal post-processing warnings.
