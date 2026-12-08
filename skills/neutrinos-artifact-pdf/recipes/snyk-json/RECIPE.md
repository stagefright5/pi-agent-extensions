# Snyk JSON to Neutrinos PDF recipe

Deterministically converts one or more native Snyk CLI JSON outputs (`snyk container test --json`, `snyk test --json`, or `snyk test --all-projects --json`) into a consolidated, formal Neutrinos-branded PDF report — with optional CSV export, automatic `check_figures.py` verification, leak checks, and optional 2×2 contact-sheet previews.

Prefer this recipe over `sarif` when running Snyk CLI directly: Snyk's native `--json` includes structured `fixedIn` arrays, full OS + application dependency layers, base OS metadata, dependency counts, CVSS v4.0/v3.1 details, reference URLs, and license policy issues.

## Quick start

```bash
# Directory of snyk container test --json files -> verified Neutrinos PDF + CSV + 2x2 previews
python3 <skill-dir>/recipes/snyk-json/snyk_to_pdf.py ./scans/ \
  --title "Snyk Container Scan Report" \
  --csv "Neutrinos - Snyk Container Scan Report.csv" \
  --preview-dir ./preview \
  -o "Neutrinos - Snyk Container Scan Report.pdf"
```

After running, inspect the generated `preview/sheet-*.png` sheets (for >8 pages, delegate visual review to a `flash` subagent), delete `preview/`, and deliver the PDF using the printed handover summary.

## CLI options

| Flag                | Default                                                            | Purpose                                                                                                    |
| ------------------- | ------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| `inputs`            | _(required)_                                                       | One or more Snyk JSON files or directories containing them (non-Snyk JSON files are skipped automatically) |
| `-o`, `--output`    | `Neutrinos - <Title>.pdf`                                          | Output PDF path                                                                                            |
| `--title`           | Auto-derived                                                       | Report title on cover, running header, and document info                                                   |
| `--subtitle`        | Auto-derived (≤72 chars)                                           | One-line cover subtitle                                                                                    |
| `--eyebrow`         | Auto (`Container Security Report` / `Open Source Security Report`) | Cover eyebrow text                                                                                         |
| `--date`            | Today (`D Month YYYY`)                                             | Report date on cover, footer, and metadata                                                                 |
| `--scanner`         | Auto (`Snyk Container` / `Snyk Open Source`)                       | Label for the `Scanned By` column and cover metadata                                                       |
| `--scanner-version` | _(omitted)_                                                        | Optional CLI version string to include (omitted by default as local tool metadata)                         |
| `--dedupe`          | `exact`                                                            | Deduplicate per repository by `(id, package, version)` (`exact`), `(id)` (`id`), or `none`                 |
| `--min-severity`    | `low`                                                              | Minimum security severity to include: `critical`, `high`, `medium`, `low`                                  |
| `--no-licenses`     | `false`                                                            | Omit Snyk license policy issues from tables and charts                                                     |
| `--include-org`     | `false`                                                            | Include Snyk organization slug from JSON (omitted and leak-checked by default)                             |
| `--exclude TERM`    | _(none, repeatable)_                                               | Redact term case-insensitively and verify 0 PDF matches remain                                             |
| `--csv PATH`        | _(none)_                                                           | Write consolidated CSV with full advisory URLs and path counts                                             |
| `--preview-dir DIR` | _(none)_                                                           | Run `scripts/render_preview.py` right after PDF verification                                               |
| `--work-dir DIR`    | Temp dir (cleaned up)                                              | Keep intermediate `report.html` and `expected.json`                                                        |
| `--no-verify`       | `false`                                                            | Skip automatic `check_figures.py` verification (not recommended)                                           |
