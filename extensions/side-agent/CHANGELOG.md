# @stagefright5/pi-side-agent

## 0.2.0

### Minor Changes

- Modernize extensions and shared libraries for Pi 1.9.0:

  - Adopt Pi 1.5–1.9 canonical APIs: native `pi.appendUsage()` for extension-owned model usage, injected `keyHint()` and `outputPad` in renderers, `decodePrintableKey()` for Kitty CSI-u and xterm `modifyOtherKeys`, `isKeyRelease()` guards, `replaceControlCharacters()`, `theme.style()`, `theme.colors` + `mixColors()` + `foregroundAnsi()`, and OSC 7501 `blocked`/`blockedKind` program status on interactive popups and dialogs.
  - Support Pi 1.6 `readonly string[]` cached render arrays across components and editors, Pi 1.8 `getShellConfig()` `commandTransport: "env"` (`SHELL_COMMAND_ENV_VAR`) and `full_output_error` in `bg-bash`, and Pi 1.7 `--agent-dir` forwarding (dropping removed `PI_TELEMETRY`) in `side-agent`.
  - Support Rex 1.0+ terminal panes where `REX_SESSION` is omitted from the environment by identifying the pane from `REX_BLOCK` and resolving `session_id` from `rex whoami --json`.
  - Register `side_agent_send` identically in parent and child sessions (while enforcing child-only execution at runtime) so forked side agents share the parent's exact system prompt and tool list and avoid turn-1 prompt cache misses.
  - Polish overlay and footer UX: frame `prompt-history-search` (fixing live theme updates) and `tool-output-browser` with `@stagefright5/pi-dialog`'s `openPopup`, add mouse wheel scrolling to `bg-bash` log view, `tool-output-browser` detail view, `pi-picker` preview pane, and `/tool-explain` settings popup, and register clickable status-bar actions for `plan-mode` and `side-agent`.

## 0.1.0

### Minor Changes

- 8de87bf: Add `@stagefright5/pi-side-agent`: `/side` opens an independent, fully capable side agent in a right-hand Rex split. It starts from an immutable, verified copy of the active branch through the last completed turn (including compactions, context edits, and extension state), runs as its own Pi process and session with reconstructed configuration and tool/model validation, and can be closed and reopened. `/side send` (or the child-only `side_agent_send` tool for explicit user send requests) and `/side inbox` return an explicitly reviewed, attributed result to the main conversation without starting a model turn or importing it twice.

### Patch Changes

- 426fdf0: Use semantic theme backgrounds in shared picker, popup, and composer surfaces instead of deriving dark-only colors. Keep job, plan, and side-agent statuses uncolored in Pi's persistent storage and apply the active theme when the shared footer renders, with plain fallbacks for other footers. Include the updated vendored UI libraries in consuming extensions.
