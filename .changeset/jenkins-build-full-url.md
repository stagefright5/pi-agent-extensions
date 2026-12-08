---
"@stagefright5/jenkins-cli": patch
---

Print the full build URL as soon as Jenkins starts a build for both `--follow` and non-`--follow` invocations. Non-`--follow` builds now wait for start (`-w`) so the actual started build number and full URL are reported rather than returning before scheduling completes, and `--follow --verbose` repeats the build URL at completion.
