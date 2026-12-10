# @stagefright5/pi-extension-utils

## 0.3.0

### Minor Changes

- Modernize extensions and shared libraries for Pi 1.9.0:

  - Adopt Pi 1.5–1.9 canonical APIs: native `pi.appendUsage()` for extension-owned model usage, injected `keyHint()` and `outputPad` in renderers, `decodePrintableKey()` for Kitty CSI-u and xterm `modifyOtherKeys`, `isKeyRelease()` guards, `replaceControlCharacters()`, `theme.style()`, `theme.colors` + `mixColors()` + `foregroundAnsi()`, and OSC 7501 `blocked`/`blockedKind` program status on interactive popups and dialogs.
  - Support Pi 1.6 `readonly string[]` cached render arrays across components and editors, Pi 1.8 `getShellConfig()` `commandTransport: "env"` (`SHELL_COMMAND_ENV_VAR`) and `full_output_error` in `bg-bash`, and Pi 1.7 `--agent-dir` forwarding (dropping removed `PI_TELEMETRY`) in `side-agent`.
  - Polish overlay and footer UX: frame `prompt-history-search` (fixing live theme updates) and `tool-output-browser` with `@stagefright5/pi-dialog`'s `openPopup`, add mouse wheel scrolling to `bg-bash` log view, `tool-output-browser` detail view, `pi-picker` preview pane, and `/tool-explain` settings popup, and register clickable status-bar actions for `plan-mode` and `side-agent`.

## 0.2.0

### Minor Changes

- 8de87bf: Add the side-agent fork provenance contract (`SIDE_AGENT_FORK_TYPE`, `SideAgentForkData`, `isSideAgentForkEntry`) so extensions can recognise state inherited from another session.

### Patch Changes

- 426fdf0: Use semantic theme backgrounds in shared picker, popup, and composer surfaces instead of deriving dark-only colors. Keep job, plan, and side-agent statuses uncolored in Pi's persistent storage and apply the active theme when the shared footer renders, with plain fallbacks for other footers. Include the updated vendored UI libraries in consuming extensions.

## 0.1.0

### Added

- Provide shared status-line, model-status, and clickable-action contracts for independently loaded extensions, retaining the legacy status-line symbol.
- Add private JSON storage with exclusive temporary files and atomic replacement. Keep extension overrides separate from Pi settings while supporting effective legacy defaults.
- Guard delayed notifications against aborted lifetimes and revoked session contexts.
- Track provider-reported usage for UI-owned model calls independently of UI cancellation. Bound shutdown draining to one second and reject late recording into a replacement session.
- Bundle the library privately into consuming extensions during package staging.

### Notes

- Usage tracking is best-effort accounting, not a billing ledger. Callers must abort requests before draining on shutdown.
