# Deterministic PDF recipes

Deterministic recipes turn standard structured files directly into Neutrinos-branded PDFs without writing custom HTML from scratch. Each recipe handles parsing, Neutrinos styling (`assets/report.css`), WeasyPrint rendering, figure verification (`scripts/check_figures.py`), and optional preview sheet generation (`scripts/render_preview.py`) in one command.

## Available recipes

| Recipe      | Input extensions / formats                                                                                                                                                                         | Script                             | Guide                         |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- | ----------------------------- |
| `snyk-json` | Snyk CLI `--json` (`snyk container test --json`, `snyk test --json`, `--all-projects`) — preferred when running Snyk directly (includes `fixedIn`, CVSS, OS/app layers, and license policy issues) | `recipes/snyk-json/snyk_to_pdf.py` | `recipes/snyk-json/RECIPE.md` |
| `sarif`     | `.sarif`, `.sarif.json` (OASIS SARIF 2.1.0: Snyk `--sarif`, Trivy, CodeQL, Semgrep, Grype, Checkov, ESLint, etc.)                                                                                  | `recipes/sarif/sarif_to_pdf.py`    | `recipes/sarif/RECIPE.md`     |

## Adding a new recipe

Create `recipes/<name>/` containing:

1. `RECIPE.md` — Supported inputs, CLI flags, field mapping, and example invocations.
2. `<name>_to_pdf.py` — Standalone Python 3 script (standard library only; invokes `weasyprint`, `scripts/check_figures.py`, and optionally `scripts/render_preview.py`) that:
   - Accepts one or more input files or directories plus `-o <output.pdf>`.
   - Links directly to `../../assets/report.css` and follows all Neutrinos cover, TOC, table (`178mm` fixed colgroups), chart, and font rules.
   - Supports `--title`, `--subtitle`, `--eyebrow`, `--date`, `--exclude <term>` (repeatable), `--preview-dir <dir>`, `--work-dir <dir>`, and `--csv <path>` where tabular export makes sense.
   - Generates `expected.json` from the parsed raw input and runs `scripts/check_figures.py` automatically before exiting.
   - Verifies zero matches for every `--exclude` term via `pdftotext`.
   - Prints a concise handover summary (page count, verified figures count, font check, omissions).
3. Register the recipe in the table above and in the `SKILL.md` recipe table.
