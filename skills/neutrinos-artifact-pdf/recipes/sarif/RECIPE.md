# SARIF to Neutrinos PDF recipe

Deterministically converts one or more OASIS SARIF 2.1.0 files (`.sarif`, `.sarif.json`) or a directory of SARIF files into a formal Neutrinos-branded PDF report — plus optional CSV export, automatic `check_figures.py` verification, `--exclude` leak verification, and optional 2×2 contact-sheet previews.

Works across Snyk (`snyk container test --sarif`, `snyk code test --sarif`, `snyk test --sarif`), Trivy (`-f sarif`), CodeQL, Semgrep (`--sarif`), Grype (`-o sarif`), Checkov, ESLint, and any compliant SARIF 2.1.0 producer.

## Quick start

```bash
# Single .sarif file -> verified Neutrinos PDF + 2x2 contact-sheet previews
python3 <skill-dir>/recipes/sarif/sarif_to_pdf.py scan.sarif \
  -o "Neutrinos - Security Scan Report.pdf" \
  --preview-dir ./preview

# Multiple files or a directory -> consolidated PDF + companion CSV
python3 <skill-dir>/recipes/sarif/sarif_to_pdf.py ./sarif-dir/ \
  --title "Container & Code Security Scan" \
  --csv "Neutrinos - Container & Code Security Scan.csv" \
  --preview-dir ./preview \
  -o "Neutrinos - Container & Code Security Scan.pdf"
```

After running, inspect the generated `preview/sheet-*.png` (or `preview/page-*.png`) images, delete `preview/`, and deliver the PDF using the handover summary printed by the script.

## CLI options

| Flag                     | Default                   | Purpose                                                                                                  |
| ------------------------ | ------------------------- | -------------------------------------------------------------------------------------------------------- |
| `inputs`                 | _(required)_              | One or more `.sarif` / `.sarif.json` files or directories containing them                                |
| `-o`, `--output`         | `Neutrinos - <Title>.pdf` | Output PDF path                                                                                          |
| `--title`                | Auto-derived              | Report title on cover, running header, and document info                                                 |
| `--subtitle`             | Auto-derived (≤72 chars)  | One-line cover subtitle                                                                                  |
| `--eyebrow`              | `Security Scan Report`    | Cover eyebrow label                                                                                      |
| `--date`                 | Today (`D Month YYYY`)    | Report date on cover, footer, and metadata                                                               |
| `--group-by`             | `target`                  | Group findings by `target` (run/repo/image), `rule`, or `severity`                                       |
| `--mode`                 | `auto`                    | Table columns: `auto` (per-target SAST vs SCA detection), `sast`, or `sca`                               |
| `--dedupe`               | `exact`                   | Deduplicate within each target: `exact`, `rule`, or `none`                                               |
| `--merge-runs`           | `auto`                    | Merge multiple `runs[]` in one SARIF file (e.g. Snyk Container OS + app runs): `auto`, `always`, `never` |
| `--omit-licenses`        | `false`                   | Omit Snyk license policy rules (`snyk:lic:*`)                                                            |
| `--min-severity`         | `note`                    | Minimum severity to include: `critical`, `high`, `medium`, `low`, `note`                                 |
| `--include-suppressed`   | `false`                   | Include SARIF-suppressed results in active finding tables                                                |
| `--include-tool-version` | `false`                   | Append tool semantic versions to scanner names (omitted by default as local tool metadata)               |
| `--keep-abs-paths`       | `false`                   | Keep absolute `/Users/...` or `/home/...` path prefixes (stripped by default)                            |
| `--exclude TERM`         | _(none, repeatable)_      | Redact internal term case-insensitively and verify 0 PDF matches remain                                  |
| `--csv PATH`             | _(none)_                  | Write consolidated CSV with full advisory URLs and raw fields                                            |
| `--preview-dir DIR`      | _(none)_                  | Run `scripts/render_preview.py` right after PDF verification                                             |
| `--work-dir DIR`         | Temp dir (cleaned up)     | Keep intermediate `report.html` and `expected.json` for inspection or follow-up edits                    |
| `--no-verify`            | `false`                   | Skip automatic `check_figures.py` verification (not recommended)                                         |

## SARIF 2.1.0 mapping rules

- **Severity:** Explicit `properties.severity` / `problem.severity` → numeric `security-severity` / `cvssv3_baseScore` / `cvssScore` (`≥ 9.0` Critical, `≥ 7.0` High, `≥ 4.0` Medium, `> 0.0` Low, `0.0` Note) → `tags` (`severity/*`) → SARIF `level` (`error` → High, `warning` → Medium, `note` → Low, `none` → Note).
- **Target name:** `run.properties` (`target`, `imageName`, `artifactName`, `repository`) → `versionControlProvenance[0].repositoryUri` → `automationDetails.id` → input filename stem.
- **Columns (`--mode auto`):** Automatically renders SCA columns (`Severity | Score | Package | Installed | Fixed In | Advisory / Rule | Scanner`) for container/dependency runs where package metadata is present, and SAST columns (`Severity | Score | Rule / CWE | Location | Finding & Advisory | Scanner`) for code/IaC runs.
- **Verification:** Automatically writes `expected.json` from the parsed raw SARIF metrics and runs `scripts/check_figures.py`. Exits non-zero if any figure check or `--exclude` check fails.
