# @stagefright5/jenkins-cli

## 0.1.3

### Patch Changes

- d67f522: Print the full build URL as soon as Jenkins starts a build for both `--follow` and non-`--follow` invocations. Non-`--follow` builds now wait for start (`-w`) so the actual started build number and full URL are reported rather than returning before scheduling completes, and `--follow --verbose` repeats the build URL at completion.

## 0.1.2

### Patch Changes

- Support `--help` and `-h` consistently for every public command, plus `jenkins help COMMAND`. Show command-specific arguments, options, examples, and safety guidance without loading configuration, accessing credentials, or contacting Jenkins. Share help with the legacy helper entry points and preserve upstream help arguments after the pass-through separator.

## 0.1.1

### Patch Changes

- Extract the Jenkins implementation into the independent `@stagefright5/jenkins-cli` npm package with the `jenkins` executable and a package-identifying `--version` command. The CLI has no pi runtime dependency and preserves existing profiles, configuration locations, credential providers, build safeguards, and artifact protections.

  The Jenkins operations skill now invokes `jenkins` on PATH and checks for a supported CLI version. Install `@stagefright5/jenkins-cli@0.1` separately; the skill no longer bundles scripts. Replace old skill-relative script invocations with `jenkins`, `jenkins configure`, `jenkins inspect JOB`, or `jenkins build JOB`.
