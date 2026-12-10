# @stagefright5/pi-tool-explain

## 0.3.0

### Minor Changes

- Modernize extensions and shared libraries for Pi 1.9.0:

  - Adopt Pi 1.5–1.9 canonical APIs: native `pi.appendUsage()` for extension-owned model usage, injected `keyHint()` and `outputPad` in renderers, `decodePrintableKey()` for Kitty CSI-u and xterm `modifyOtherKeys`, `isKeyRelease()` guards, `replaceControlCharacters()`, `theme.style()`, `theme.colors` + `mixColors()` + `foregroundAnsi()`, and OSC 7501 `blocked`/`blockedKind` program status on interactive popups and dialogs.
  - Support Pi 1.6 `readonly string[]` cached render arrays across components and editors, Pi 1.8 `getShellConfig()` `commandTransport: "env"` (`SHELL_COMMAND_ENV_VAR`) and `full_output_error` in `bg-bash`, and Pi 1.7 `--agent-dir` forwarding (dropping removed `PI_TELEMETRY`) in `side-agent`.
  - Polish overlay and footer UX: frame `prompt-history-search` (fixing live theme updates) and `tool-output-browser` with `@stagefright5/pi-dialog`'s `openPopup`, add mouse wheel scrolling to `bg-bash` log view, `tool-output-browser` detail view, `pi-picker` preview pane, and `/tool-explain` settings popup, and register clickable status-bar actions for `plan-mode` and `side-agent`.
  - Honor configured `thinkingLevel` (`off` through `max`) in `tool-explain` settings instead of always hardcoding `minimal`.

## 0.2.1

### Patch Changes

- 426fdf0: Use semantic theme backgrounds in shared picker, popup, and composer surfaces instead of deriving dark-only colors. Keep job, plan, and side-agent statuses uncolored in Pi's persistent storage and apply the active theme when the shared footer renders, with plain fallbacks for other footers. Include the updated vendored UI libraries in consuming extensions.

## 0.2.0

### Minor Changes

- e6f91bf: `/tool-explain` opens as a framed pi-dialog popup with a subtitle that summarizes the current selection.

## 0.1.1

### Patch Changes

- 35e3d62: Bind tool explanations to tool-call IDs so argument preparation cannot hide a generated label. Fix bash rows whose transcript contains `timeout: null` while execution receives no timeout field. Persist call bindings for session restoration, share pending summaries across equivalent calls, and retain bindings when reusing cached labels without another model request.

## 0.1.0

### Added

- Explain all top-level tool calls by default. Use `/tool-explain` to choose tools and persist the selection separately from Pi's settings.
- Show summaries, timing, and errors in collapsed rows; retain original arguments, output, and native edit diffs when expanded.
- Summarize codemode calls with call/failure counts, timings, and details for up to three failed nested calls. Save summaries in the session for reuse after resume.
- Select a low-cost model from the session's provider or use the configured summary model. Track provider-reported summary usage.

### Fixed

- Obtain summary text through a structured `label` tool call with minimal reasoning so working notes cannot become the row label. Remove the output-token cap; a reply without a label marks the summary as failed.
- Use consistent calling, running, completed, and failed headers. Preserve unknown self-owned renderers and configured exclusions.
- Guard delayed notifications and usage recording across cancellation and session shutdown; skip unconfigured summaries when no current model exists.
