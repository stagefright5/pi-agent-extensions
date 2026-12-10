# @stagefright5/pi-plan-mode

## 0.4.0

### Minor Changes

- Modernize extensions and shared libraries for Pi 1.9.0:

  - Adopt Pi 1.5–1.9 canonical APIs: native `pi.appendUsage()` for extension-owned model usage, injected `keyHint()` and `outputPad` in renderers, `decodePrintableKey()` for Kitty CSI-u and xterm `modifyOtherKeys`, `isKeyRelease()` guards, `replaceControlCharacters()`, `theme.style()`, `theme.colors` + `mixColors()` + `foregroundAnsi()`, and OSC 7501 `blocked`/`blockedKind` program status on interactive popups and dialogs.
  - Support Pi 1.6 `readonly string[]` cached render arrays across components and editors, Pi 1.8 `getShellConfig()` `commandTransport: "env"` (`SHELL_COMMAND_ENV_VAR`) and `full_output_error` in `bg-bash`, and Pi 1.7 `--agent-dir` forwarding (dropping removed `PI_TELEMETRY`) in `side-agent`.
  - Polish overlay and footer UX: frame `prompt-history-search` (fixing live theme updates) and `tool-output-browser` with `@stagefright5/pi-dialog`'s `openPopup`, add mouse wheel scrolling to `bg-bash` log view, `tool-output-browser` detail view, `pi-picker` preview pane, and `/tool-explain` settings popup, and register clickable status-bar actions for `plan-mode` and `side-agent`.

## 0.3.1

### Patch Changes

- 8de87bf: Side-agent forks keep Plan Mode's restrictions and plan history but write their first revision to a new plan repository, seeded with the inherited plan, so they never overwrite the parent's plan files. Forking never approves a plan.
- 426fdf0: Use semantic theme backgrounds in shared picker, popup, and composer surfaces instead of deriving dark-only colors. Keep job, plan, and side-agent statuses uncolored in Pi's persistent storage and apply the active theme when the shared footer renders, with plain fallbacks for other footers. Include the updated vendored UI libraries in consuming extensions.

## 0.3.0

### Minor Changes

- e6f91bf: Plan review, diff, summary, and Q&A open in the shared pi-dialog popup: a framed card with the kind, title, iteration, and scroll position in its border and a drop shadow. The revision editor and the summary spinner use matching popups. Keys, mouse selection, copy, and cancellation are unchanged.

## 0.2.0

### Changed

- Rebuild review, diff, summary, and Q&A views on public TUI APIs. Use one panel color, an inset document, scroll position, and a highlighted approval action.
- Show line and character counts and the current section while `plan_output` streams.
- Activate the planning tool only in plan mode and reconstruct plan state from the current branch's messages and tool results.
- Shorten planning and summary prompts without removing approval or revision rules.

### Fixed

- Serialize transactional saves and support cancellation. Store new plans under the configured agent directory while retaining saved paths and legacy snapshots.
- Keep legacy restoration read-only until new activity.
- Guard delayed notifications against retired sessions, preserve reported summary usage during cancellation, and bound shutdown draining.
- Skip unconfigured summaries when there is no current model. Record UI-summary usage separately for the status bar.
- Preserve the tool background behind truncated plan titles.

## 0.1.2

### Patch changes

- 20125b0: Generate package licenses and publication metadata from shared workspace defaults. Publish staged runtime-only packages with generated installation instructions and repository links, while preserving build-free source development. Keep package catalogues and Pi resource indexes synchronized and validate published tarball contents.

## 0.1.1

### Patch changes

- b54d008: Rewrite the README, SKILL.md, and reference docs in plain language: sentence-case headings, shorter sentences, active voice, and no em dashes or filler. Skill instructions keep the same steps and rules.
