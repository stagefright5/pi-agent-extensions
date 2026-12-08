#!/usr/bin/env python3
"""Verify that every expected figure or phrase appears in a PDF's text.

    python3 check_figures.py report.pdf expected.json

expected.json must contain a JSON array of strings, such as ["77,138", "33.8 req/s", "≤ 223 ms"].
Build it from raw data, the source document, or original script output, not from the HTML
generator. Using the HTML generator only confirms the generator agrees with itself.

This script collapses whitespace and checks layout-preserving, reading-order, and raw content-stream
pdftotext output (so strings wrapped across lines in narrow table cells still match without column
interleaving). It exits with status 1 when any expected string is missing.
"""
import json
import re
import subprocess
import sys

INVISIBLE_BREAKS = re.compile(r'[\u00ad\u200b\u200c\u200d\ufeff]')


def extract_text(pdf, mode):
    flags = [] if mode == 'default' else [f'-{mode}']
    return subprocess.run(['pdftotext'] + flags + [pdf, '-'], capture_output=True, text=True, check=True).stdout


def norm(s):
    s = INVISIBLE_BREAKS.sub('', s)
    return re.sub(r'\s+', ' ', s).strip()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    pdf, expected_path = sys.argv[1], sys.argv[2]
    with open(expected_path, encoding='utf-8') as f:
        expected = [e for e in json.load(f) if isinstance(e, str) and e.strip() and e.strip() != '—']
    texts = [norm(extract_text(pdf, m)) for m in ('layout', 'default', 'raw')]
    squeezed = '\n'.join(t.replace(' ', '') for t in texts)
    missing = [
        e for e in expected
        if not any(norm(e) in t for t in texts) and norm(e).replace(' ', '') not in squeezed
    ]
    print(f'{len(expected) - len(missing)} of {len(expected)} expected strings found')
    for m in missing:
        print('  MISSING:', m)
    sys.exit(1 if missing else 0)


if __name__ == '__main__':
    main()
