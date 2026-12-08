#!/usr/bin/env python3
"""Deterministic Snyk CLI JSON -> Neutrinos formal PDF report generator.

Supports `snyk container test --json` (OS + nested applications[] + licenses),
`snyk test --json`, and `snyk test --all-projects --json` (list of project JSONs).
Generates HTML styled with assets/report.css, renders the PDF with WeasyPrint,
verifies figures with scripts/check_figures.py, checks excluded terms / tenant
org leaks via pdftotext, and optionally renders preview contact sheets.
"""
import argparse
import csv
import datetime
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
ASSETS_DIR = SKILL_DIR / 'assets'
SCRIPTS_DIR = SKILL_DIR / 'scripts'
REPORT_CSS = ASSETS_DIR / 'report.css'
CHECK_FIGURES = SCRIPTS_DIR / 'check_figures.py'
RENDER_PREVIEW = SCRIPTS_DIR / 'render_preview.py'

SEV_ORDER = ['Critical', 'High', 'Medium', 'Low']
SEV_RANK = {name: idx for idx, name in enumerate(SEV_ORDER)}
SEV_COLOR = {
    'Critical': '#C81E1E',
    'High': '#B45309',
    'Medium': '#0066FF',
    'Low': '#64748B',
}
CHART_PALETTE = ['#0066FF', '#00053D', '#7FB2FF', '#94A3B8', '#1863DC', '#CBD5E1']
GHSA_RE = re.compile(r'\bGHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}\b', re.IGNORECASE)
CVE_RE = re.compile(r'\bCVE-\d{4}-\d{4,7}\b', re.IGNORECASE)


def esc(text):
    return html.escape(str(text or ''), quote=True)


def clean_ws(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def truncate(text, limit):
    text = clean_ws(text)
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip(' ,;:-') + '…'


def plural(n, singular, plural_form=None):
    return singular if n == 1 else (plural_form or f'{singular}s')


def apply_exclusions(text, excludes):
    if not text or not excludes:
        return text
    out = str(text)
    for term in excludes:
        if term:
            out = re.sub(re.escape(term), '[redacted]', out, flags=re.IGNORECASE)
    return out


def is_snyk_doc(obj):
    if isinstance(obj, dict):
        return (
            'vulnerabilities' in obj
            or 'applications' in obj
            or ('ok' in obj and ('packageManager' in obj or 'projectName' in obj))
        )
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        return any(is_snyk_doc(x) for x in obj)
    return False


def discover_snyk_files(inputs):
    candidates = []
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            for f in sorted(p.rglob('*.json')):
                bn = f.name.lower()
                if bn.startswith('_') or bn.endswith('.sarif.json') or bn in ('expected.json', 'consolidated_data.json'):
                    continue
                candidates.append(f)
        elif p.is_file():
            candidates.append(p)
        else:
            raise FileNotFoundError(f'Input path not found: {raw}')

    seen = set()
    valid = []
    skipped = []
    for f in candidates:
        if f in seen:
            continue
        seen.add(f)
        try:
            data = json.load(open(f, encoding='utf-8'))
        except Exception:
            skipped.append(f.name)
            continue
        if is_snyk_doc(data):
            valid.append((f, data))
        else:
            skipped.append(f.name)

    if not valid:
        raise ValueError('No valid Snyk JSON scan files found in inputs.')
    return valid, skipped


def parse_severity(val):
    w = str(val or '').strip().lower()
    return {
        'critical': 'Critical',
        'high': 'High',
        'medium': 'Medium',
        'moderate': 'Medium',
        'low': 'Low',
    }.get(w, 'Low')


def extract_cvss_score(v):
    sc = v.get('cvssScore')
    if isinstance(sc, (int, float)) and not isinstance(sc, bool):
        return float(sc)
    for src in v.get('cvssSources') or []:
        if isinstance(src, dict) and src.get('type') == 'primary':
            bs = src.get('baseScore')
            if isinstance(bs, (int, float)):
                return float(bs)
    for src in v.get('cvssSources') or []:
        if isinstance(src, dict) and isinstance(src.get('baseScore'), (int, float)):
            return float(src['baseScore'])
    return None


def extract_repo_and_tag(doc, file_path):
    proj = str(doc.get('projectName') or '').strip()
    path = str(doc.get('path') or '').strip()
    is_container = proj.startswith('docker-image|') or bool(doc.get('docker'))

    if proj.startswith('docker-image|'):
        repo = proj[len('docker-image|'):].strip()
        tag = ''
        if path.startswith(repo + ':'):
            # Snyk container path often duplicates repo suffix after tag: repo:tag/sub/repo
            tag = path[len(repo) + 1:].split('/', 1)[0].strip()
        elif ':' in path and not path.startswith('/'):
            # Fallback if path has registry/repo:tag
            before_slash = path
            if repo in path:
                idx = path.find(repo)
                after = path[idx + len(repo):]
                if after.startswith(':'):
                    tag = after[1:].split('/', 1)[0].strip()
        return repo, tag, is_container

    name = proj or str(doc.get('displayTargetFile') or '').strip() or file_path.stem
    return name, '', is_container


def extract_advisory_links(v):
    vid = str(v.get('id') or '').strip()
    ids = v.get('identifiers') or {}
    cves = sorted(set(str(c).upper() for c in (ids.get('CVE') or []) if c))
    cwes = sorted(set(str(c).upper() for c in (ids.get('CWE') or []) if c))

    ghsas = []
    for g in ids.get('GHSA') or []:
        if g and str(g) not in ghsas:
            ghsas.append(str(g))

    ref_urls = []
    ghsa_url = ''
    for ref in v.get('references') or []:
        u = (ref or {}).get('url')
        if isinstance(u, str) and u.startswith(('http://', 'https://')):
            ref_urls.append(u)
            m = GHSA_RE.search(u)
            if m:
                gid = m.group(0)
                if gid not in ghsas:
                    ghsas.append(gid)
                if not ghsa_url:
                    ghsa_url = u

    snyk_url = str(v.get('url') or '').strip()
    if not snyk_url.startswith(('http://', 'https://')):
        if vid.startswith('SNYK-'):
            snyk_url = f'https://security.snyk.io/vuln/{vid}'
        else:
            snyk_url = ''

    links = []
    if cves:
        links.append((cves[0], f'https://nvd.nist.gov/vuln/detail/{cves[0]}'))
    if ghsas:
        links.append((ghsas[0], ghsa_url or f'https://github.com/advisories/{ghsas[0]}'))
    if snyk_url:
        links.append((vid, snyk_url))
    elif ref_urls and not links:
        links.append((vid or 'Advisory', ref_urls[0]))

    all_urls = []
    for _, u in links:
        if u and u not in all_urls:
            all_urls.append(u)
    for u in ref_urls:
        if u not in all_urls:
            all_urls.append(u)

    return cves, ghsas, cwes, links, all_urls


def normalize_snyk_entry(v, is_os, parent_pm, scanner_label, excludes):
    vid = apply_exclusions(str(v.get('id') or 'unknown').strip(), excludes)
    is_license = (v.get('type') == 'license') or vid.lower().startswith('snyk:lic:')
    sev = parse_severity(v.get('severityWithCritical') or v.get('severity'))
    score = None if is_license else extract_cvss_score(v)
    pkg = apply_exclusions(str(v.get('packageName') or v.get('name') or '—').strip(), excludes)
    ver = apply_exclusions(str(v.get('version') or '—').strip(), excludes)
    eco = str(v.get('packageManager') or parent_pm or '').strip()
    layer = 'OS' if is_os else 'APP'

    fixed_raw = v.get('fixedIn') or []
    fixed_list = []
    if isinstance(fixed_raw, list):
        for x in fixed_raw:
            s = str(x).strip()
            if s and s not in fixed_list:
                fixed_list.append(s)
    elif isinstance(fixed_raw, str) and fixed_raw.strip():
        fixed_list.append(fixed_raw.strip())

    lic_name = ''
    if is_license:
        lic_name = str(v.get('license') or '').strip()
        if not lic_name and ':' in vid:
            lic_name = vid.rsplit(':', 1)[-1]
        lic_name = apply_exclusions(lic_name or 'License policy', excludes)

    cves, ghsas, cwes, links, all_urls = extract_advisory_links(v)
    title = apply_exclusions(clean_ws(v.get('title') or ''), excludes)

    return {
        'id': vid,
        'is_license': is_license,
        'license': lic_name,
        'title': title,
        'severity': sev,
        'score': score,
        'score_str': f'{score:.1f}' if score is not None else '—',
        'package': pkg,
        'version': ver,
        'fixed_in': fixed_list,
        'ecosystem': eco,
        'layer': layer,
        'cves': cves,
        'ghsas': ghsas,
        'cwes': cwes,
        'links': links,
        'all_urls': all_urls,
        'scanner': scanner_label,
        'paths': 1,
    }


def parse_snyk_inputs(file_docs, args):
    repos = []
    all_sec = []
    all_lic = []
    orgs_found = set()
    any_container = False
    min_rank = SEV_RANK[args.min_severity.capitalize()]

    # Flatten list-of-projects JSONs (from --all-projects)
    expanded = []
    for fpath, data in file_docs:
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and is_snyk_doc(item):
                    expanded.append((fpath, item))
        else:
            expanded.append((fpath, data))

    for fpath, doc in expanded:
        if doc.get('org'):
            orgs_found.add(str(doc['org']).strip())

        repo_name, tag, is_container = extract_repo_and_tag(doc, fpath)
        if is_container:
            any_container = True

        repo_clean = apply_exclusions(repo_name, args.exclude)
        tag_clean = apply_exclusions(tag, args.exclude)
        display_ref = f'{repo_clean}:{tag_clean}' if tag_clean else repo_clean

        default_scanner = 'Snyk Container' if is_container else 'Snyk Open Source'
        scanner_base = args.scanner or default_scanner
        scanner_label = f'{scanner_base} ({args.scanner_version})' if args.scanner_version else scanner_base
        scanner_label = apply_exclusions(scanner_label, args.exclude)

        base_os = clean_ws(((doc.get('docker') or {}).get('os') or {}).get('prettyName') or '')
        if not base_os:
            base_os = str(doc.get('packageManager') or '—').strip()
        base_os = apply_exclusions(base_os, args.exclude)
        platform = apply_exclusions(str(doc.get('platform') or '').strip(), args.exclude)

        dep_count = int(doc.get('dependencyCount') or 0)
        raw_items = []
        root_pm = str(doc.get('packageManager') or '').strip()
        for v in doc.get('vulnerabilities') or []:
            if isinstance(v, dict):
                raw_items.append((v, is_container, root_pm))

        for app in doc.get('applications') or []:
            if not isinstance(app, dict):
                continue
            dep_count += int(app.get('dependencyCount') or 0)
            app_pm = str(app.get('packageManager') or '').strip()
            for v in app.get('vulnerabilities') or []:
                if isinstance(v, dict):
                    raw_items.append((v, False, app_pm))

        sec_seen = {}
        sec_list = []
        lic_seen = {}
        lic_list = []
        raw_sec_paths = 0
        raw_lic_paths = 0

        for v, is_os, pm in raw_items:
            item = normalize_snyk_entry(v, is_os, pm, scanner_label, args.exclude)
            item['repo'] = repo_clean
            item['tag'] = tag_clean
            item['full_ref'] = display_ref
            item['source_file'] = apply_exclusions(fpath.name, args.exclude)

            if item['is_license']:
                if args.no_licenses:
                    continue
                raw_lic_paths += 1
                dkey = (item['id'], item['package'], item['version']) if args.dedupe == 'exact' else ((item['id'],) if args.dedupe == 'id' else None)
                if dkey is not None and dkey in lic_seen:
                    lic_seen[dkey]['paths'] += 1
                    continue
                if dkey is not None:
                    lic_seen[dkey] = item
                lic_list.append(item)
            else:
                if SEV_RANK[item['severity']] > min_rank:
                    continue
                raw_sec_paths += 1
                dkey = (item['id'], item['package'], item['version']) if args.dedupe == 'exact' else ((item['id'],) if args.dedupe == 'id' else None)
                if dkey is not None and dkey in sec_seen:
                    existing = sec_seen[dkey]
                    existing['paths'] += 1
                    for fx in item['fixed_in']:
                        if fx not in existing['fixed_in']:
                            existing['fixed_in'].append(fx)
                    if item['score'] is not None and (existing['score'] is None or item['score'] > existing['score']):
                        existing['score'] = item['score']
                        existing['score_str'] = item['score_str']
                    continue
                if dkey is not None:
                    sec_seen[dkey] = item
                sec_list.append(item)

        sec_list.sort(key=lambda x: (SEV_RANK[x['severity']], -(x['score'] if x['score'] is not None else -1.0), x['package'], x['id']))
        lic_list.sort(key=lambda x: (SEV_RANK[x['severity']], x['license'], x['package']))

        for x in sec_list:
            x['fix_str'] = ', '.join(x['fixed_in']) if x['fixed_in'] else 'No fix listed'

        all_sec.extend(sec_list)
        all_lic.extend(lic_list)

        repos.append({
            'repo': repo_clean,
            'tag': tag_clean,
            'full_ref': display_ref,
            'short_name': repo_clean.split('/')[-1],
            'source_file': apply_exclusions(fpath.name, args.exclude),
            'scanner': scanner_label,
            'base_os': base_os,
            'platform': platform,
            'dep_count': dep_count,
            'sec_findings': sec_list,
            'lic_findings': lic_list,
            'sec_counts': Counter(x['severity'] for x in sec_list),
            'lic_counts': Counter(x['severity'] for x in lic_list),
            'os_sec_count': sum(1 for x in sec_list if x['layer'] == 'OS'),
            'app_sec_count': sum(1 for x in sec_list if x['layer'] == 'APP'),
            'raw_sec_paths': raw_sec_paths,
            'raw_lic_paths': raw_lic_paths,
        })

    return {
        'repos': repos,
        'sec_findings': all_sec,
        'lic_findings': all_lic,
        'orgs_found': sorted(orgs_found),
        'any_container': any_container,
        'total_deps': sum(r['dep_count'] for r in repos),
        'total_raw_sec': sum(r['raw_sec_paths'] for r in repos),
        'total_raw_lic': sum(r['raw_lic_paths'] for r in repos),
    }


def make_mini_bar_svg(items, color='#0066FF', empty_label='No findings'):
    items = items[:12]
    if not items or max(v for _, v in items) == 0:
        return (
            '<svg viewBox="0 0 420 178" xmlns="http://www.w3.org/2000/svg">'
            f'<text x="210" y="92" text-anchor="middle" fill="#64748B" font-size="11">{esc(empty_label)}</text>'
            '</svg>'
        )

    max_v = max(v for _, v in items)
    n = len(items)
    short_labels = [truncate(lbl, 16 if n <= 5 else 14) for lbl, _ in items]
    if n > 4:
        # Reserve enough left margin so the first rotated (-28 deg) label never clips
        left = min(92, max(48, int(len(short_labels[0]) * 5.2)))
    else:
        left = 24
    right, top, bottom = 10, 18, 56
    plot_w = 420 - left - right
    plot_h = 178 - top - bottom
    slot_w = plot_w / n
    bar_w = min(28, slot_w * 0.62)

    parts = [
        '<svg viewBox="0 0 420 178" xmlns="http://www.w3.org/2000/svg">',
        f'<line x1="{left}" y1="{top + plot_h}" x2="{420 - right}" y2="{top + plot_h}" stroke="#CBD5E1" stroke-width="0.8"/>',
    ]
    for frac in (0.5, 1.0):
        gy = top + plot_h * (1 - frac)
        parts.append(f'<line x1="{left}" y1="{gy:.1f}" x2="{420 - right}" y2="{gy:.1f}" stroke="#E2E8F0" stroke-width="0.6" stroke-dasharray="2,2"/>')

    for i, ((lbl, val), short_lbl) in enumerate(zip(items, short_labels)):
        cx = left + slot_w * (i + 0.5)
        bh = (val / max_v) * plot_h if max_v else 0
        bx = cx - bar_w / 2
        by = top + plot_h - bh
        parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{max(bh, 1.5):.1f}" rx="2" fill="{color}"/>')
        parts.append(f'<text x="{cx:.1f}" y="{by - 4:.1f}" text-anchor="middle" fill="#00053D" font-size="8.2" font-weight="600">{val:,}</text>')
        if n > 4:
            parts.append(
                f'<text x="{cx:.1f}" y="{top + plot_h + 10:.1f}" text-anchor="end" fill="#475569" font-size="7.0" '
                f'transform="rotate(-28 {cx:.1f} {top + plot_h + 10:.1f})">{esc(short_lbl)}</text>'
            )
        else:
            parts.append(f'<text x="{cx:.1f}" y="{top + plot_h + 14:.1f}" text-anchor="middle" fill="#475569" font-size="7.8">{esc(short_lbl)}</text>')

    parts.append('</svg>')
    return ''.join(parts)


def sev_badge(sev):
    cls = {'Critical': 'sev-crit', 'High': 'sev-high', 'Medium': 'sev-med', 'Low': 'sev-low'}.get(sev, 'sev-low')
    return f'<span class="sev {cls}">{esc(sev)}</span>'


def render_sec_table(sec_list):
    # 15 + 11 + 38 + 18 + 20 + 52 + 24 = 178mm
    cols = (
        '<colgroup>'
        '<col style="width:15mm"><col style="width:11mm"><col style="width:38mm">'
        '<col style="width:18mm"><col style="width:20mm"><col style="width:52mm"><col style="width:24mm">'
        '</colgroup>'
    )
    thead = (
        '<thead><tr>'
        '<th class="l">Severity</th><th>Score</th><th class="l">Package Name</th>'
        '<th class="l">Version</th><th class="l">Fix Version</th>'
        '<th class="l">Advisory Links</th><th class="l">Scanned By</th>'
        '</tr></thead>'
    )
    rows = []
    for f in sec_list:
        meta_tag = ' · '.join(x for x in [f['ecosystem'].upper(), f['layer']] if x)
        pkg_html = f'{esc(f["package"])}<br><span class="sub-id">{esc(meta_tag)}</span>' if meta_tag else esc(f['package'])
        fix_cls = 'ok' if f['fixed_in'] else 'mute'

        adv_bits = []
        for idx, (lbl, url) in enumerate(f['links']):
            if idx == 0:
                adv_bits.append(f'<a class="adv" href="{esc(url)}">{esc(lbl)}</a>')
            else:
                adv_bits.append(f'<a class="adv-sub" href="{esc(url)}">{esc(lbl)}</a>')
        if not adv_bits:
            adv_bits.append(f'<b>{esc(f["id"])}</b>')
        if f['paths'] > 1:
            adv_bits.append(f'<span class="sub-id">{f["paths"]:,} dependency paths</span>')
        adv_html = '<br>'.join(adv_bits)

        rows.append(
            '<tr>'
            f'<td class="l">{sev_badge(f["severity"])}</td>'
            f'<td class="key">{esc(f["score_str"])}</td>'
            f'<td class="l wrap">{pkg_html}</td>'
            f'<td class="l wrap">{esc(f["version"])}</td>'
            f'<td class="l wrap {fix_cls}">{esc(f["fix_str"])}</td>'
            f'<td class="l wrap">{adv_html}</td>'
            f'<td class="l wrap mute">{esc(f["scanner"])}</td>'
            '</tr>'
        )
    return f'<table class="t fixed">{cols}{thead}<tbody>{"".join(rows)}</tbody></table>'


def render_lic_table(lic_list):
    # 16 + 22 + 46 + 20 + 18 + 32 + 24 = 178mm
    cols = (
        '<colgroup>'
        '<col style="width:16mm"><col style="width:22mm"><col style="width:46mm">'
        '<col style="width:20mm"><col style="width:18mm"><col style="width:32mm"><col style="width:24mm">'
        '</colgroup>'
    )
    thead = (
        '<thead><tr>'
        '<th class="l">Severity</th><th class="l">License</th><th class="l">Package Name</th>'
        '<th class="l">Version</th><th class="l">Ecosystem</th>'
        '<th class="l">Policy / Paths</th><th class="l">Scanned By</th>'
        '</tr></thead>'
    )
    rows = []
    for f in lic_list:
        path_note = f'{f["paths"]:,} paths' if f['paths'] > 1 else '1 path'
        rows.append(
            '<tr>'
            f'<td class="l">{sev_badge(f["severity"])}</td>'
            f'<td class="l wrap"><b>{esc(f["license"])}</b></td>'
            f'<td class="l wrap">{esc(f["package"])}</td>'
            f'<td class="l wrap">{esc(f["version"])}</td>'
            f'<td class="l wrap mute">{esc(f["ecosystem"] or "—")}</td>'
            f'<td class="l wrap mute">Snyk license policy ({path_note})</td>'
            f'<td class="l wrap mute">{esc(f["scanner"])}</td>'
            '</tr>'
        )
    return f'<table class="t fixed">{cols}{thead}<tbody>{"".join(rows)}</tbody></table>'


def build_html(parsed, args, report_date):
    repos = parsed['repos']
    sec = parsed['sec_findings']
    lic = parsed['lic_findings']
    n_repos = len(repos)
    n_sec = len(sec)
    n_lic = len(lic)
    has_lic = n_lic > 0
    sec_sev = Counter(x['severity'] for x in sec)
    lic_sev = Counter(x['severity'] for x in lic)
    clean_repos = sum(1 for r in repos if not r['sec_findings'] and not r['lic_findings'])
    fixable = sum(1 for x in sec if x['fixed_in'])
    os_sec = sum(r['os_sec_count'] for r in repos)
    app_sec = sum(r['app_sec_count'] for r in repos)
    platforms = sorted(set(r['platform'] for r in repos if r['platform']))
    scanners = sorted(set(r['scanner'] for r in repos))
    scanner_meta = scanners[0] if len(scanners) == 1 else f'{len(scanners)} scanners'

    default_eyebrow = 'Container Security Report' if parsed['any_container'] else 'Open Source Security Report'
    eyebrow = apply_exclusions(args.eyebrow or default_eyebrow, args.exclude)
    default_title = 'Snyk Container Scan Report' if parsed['any_container'] else 'Snyk Security Scan Report'
    title = apply_exclusions(args.title or default_title, args.exclude)

    if args.subtitle:
        subtitle = truncate(apply_exclusions(args.subtitle, args.exclude), 72)
    else:
        kind = 'security and license findings' if has_lic else 'security findings'
        subtitle = truncate(f'Consolidated {kind} across {n_repos:,} {plural(n_repos, "repository", "repositories")}', 72)

    footer_text = f'Neutrinos · {eyebrow} · {report_date}'

    # Cover title break
    cover_title_html = esc(title)
    if len(title) > 20 and ' ' in title:
        words = title.split()
        mid = max(1, len(words) // 2)
        cover_title_html = esc(' '.join(words[:mid])) + '<br>' + esc(' '.join(words[mid:]))

    # Executive summary narrative & cards
    if n_sec == 0 and n_lic == 0:
        lead_para = (
            f'All {n_repos:,} scanned {plural(n_repos, "repository", "repositories")} ({parsed["total_deps"]:,} dependencies tested) '
            f'completed with zero security vulnerabilities and zero license policy issues.'
        )
        cards_html = (
            '<div class="card wide"><div class="big ok">0</div>'
            '<div class="body"><div class="t">Clean scan across all repositories</div>'
            f'<div class="d">Tested {parsed["total_deps"]:,} dependencies with {esc(scanner_meta)}.</div></div></div>'
        )
    else:
        top_repo = max(repos, key=lambda r: (r['sec_counts']['Critical'], r['sec_counts']['High'], len(r['sec_findings'])))
        fix_pct = (fixable / n_sec * 100) if n_sec else 0.0
        lic_part = f' and {n_lic:,} unique license policy {plural(n_lic, "issue")}' if has_lic else ''
        lead_para = (
            f'Snyk scanned {n_repos:,} {plural(n_repos, "repository", "repositories")} across {parsed["total_deps"]:,} dependencies'
            + (f' ({", ".join(platforms)})' if platforms else '')
            + f', identifying {n_sec:,} unique security {plural(n_sec, "vulnerability", "vulnerabilities")} '
            f'({sec_sev["Critical"]:,} Critical, {sec_sev["High"]:,} High, {sec_sev["Medium"]:,} Medium, {sec_sev["Low"]:,} Low '
            f'across {parsed["total_raw_sec"]:,} dependency {plural(parsed["total_raw_sec"], "path")}){lic_part}. '
            f'Repositories passing with zero findings total {clean_repos:,}.'
        )
        card_items = [
            (
                f'{len(top_repo["sec_findings"]):,}',
                f'Highest-risk repository: {truncate(top_repo["short_name"], 36)}',
                f'Recorded {top_repo["sec_counts"]["Critical"]:,} Critical, {top_repo["sec_counts"]["High"]:,} High, '
                f'{top_repo["sec_counts"]["Medium"]:,} Medium, and {top_repo["sec_counts"]["Low"]:,} Low findings.',
            ),
            (
                f'{os_sec:,} / {app_sec:,}',
                'OS-layer vs application-layer findings',
                f'Container OS packages account for {os_sec:,} findings while application dependencies account for {app_sec:,}.',
            ),
            (
                f'{clean_repos:,}',
                'Clean repositories with zero findings',
                f'Out of {n_repos:,} total {plural(n_repos, "repository", "repositories")} scanned.',
            ),
        ]
        if has_lic:
            top_lics = ', '.join(f'{k}: {v:,}' for k, v in Counter(x['license'] for x in lic).most_common(4))
            card_items.append((
                f'{n_lic:,}',
                f'License policy alerts ({lic_sev["High"]:,} High, {lic_sev["Medium"]:,} Medium)',
                f'Breakdown: {top_lics}.',
            ))
        else:
            card_items.append((
                f'{fix_pct:.1f}%',
                'Vulnerabilities with listed fix versions',
                f'Snyk lists upgrade targets for {fixable:,} of {n_sec:,} unique security findings.',
            ))
        cards_html = '<div class="cards">' + ''.join(
            f'<div class="card"><div class="big">{esc(b)}</div><div class="body"><div class="t">{esc(t)}</div><div class="d">{esc(d)}</div></div></div>'
            for b, t, d in card_items
        ) + '</div>'

    # Severity horizontal bar chart
    max_sev = max([sec_sev[s] for s in SEV_ORDER] or [1]) or 1
    hbar_rows = []
    for s in SEV_ORDER:
        cnt = sec_sev[s]
        pct = (cnt / max_sev * 100) if cnt else 0
        hbar_rows.append(
            f'<tr><td class="hl">{esc(s)}</td>'
            f'<td><div class="track"><div class="fill" style="width:{pct:.1f}%;background:{SEV_COLOR[s]};opacity:0.22"></div>'
            f'<span class="val">{cnt:,}</span></div></td></tr>'
        )
    hbars_html = '<table class="hbars">' + ''.join(hbar_rows) + '</table>'

    # Mini charts
    repo_chart = [
        (r['short_name'], len(r['sec_findings']))
        for r in sorted(repos, key=lambda x: (-len(x['sec_findings']), x['short_name']))[:12]
        if len(r['sec_findings']) > 0
    ]
    eco_chart = Counter((x['ecosystem'] or x['layer']).lower() for x in sec).most_common(12)
    charts_html = (
        '<div class="mini-grid">'
        f'<div class="mini"><h4>Security findings by repository (top 12)</h4>{make_mini_bar_svg(repo_chart, CHART_PALETTE[0], "All repositories clean")}</div>'
        f'<div class="mini"><h4>Security findings by ecosystem</h4>{make_mini_bar_svg(eco_chart, CHART_PALETTE[1], "No findings")}</div>'
        '</div>'
        '<div class="legend">'
        f'<span><i style="background:{CHART_PALETTE[0]}"></i>Unique security findings per repository</span>'
        f'<span><i style="background:{CHART_PALETTE[1]}"></i>Unique findings per package ecosystem</span>'
        '</div>'
    )

    # Overview table (exact 178mm)
    if has_lic:
        # 56 + 34 + 14 + 11 + 11 + 11 + 11 + 15 + 15 = 178mm
        ov_cols = (
            '<colgroup><col style="width:56mm"><col style="width:34mm"><col style="width:14mm">'
            '<col style="width:11mm"><col style="width:11mm"><col style="width:11mm"><col style="width:11mm">'
            '<col style="width:15mm"><col style="width:15mm"></colgroup>'
        )
        ov_head = '<thead><tr><th class="l">Repository &amp; Tag</th><th class="l">Base OS / PM</th><th>Deps</th><th>Crit</th><th>High</th><th>Med</th><th>Low</th><th>Sec</th><th>Lic</th></tr></thead>'
    else:
        # 64 + 36 + 16 + 12 + 12 + 12 + 12 + 14 = 178mm
        ov_cols = (
            '<colgroup><col style="width:64mm"><col style="width:36mm"><col style="width:16mm">'
            '<col style="width:12mm"><col style="width:12mm"><col style="width:12mm"><col style="width:12mm">'
            '<col style="width:14mm"></colgroup>'
        )
        ov_head = '<thead><tr><th class="l">Repository &amp; Tag</th><th class="l">Base OS / PM</th><th>Deps</th><th>Crit</th><th>High</th><th>Med</th><th>Low</th><th>Total</th></tr></thead>'

    ov_rows = []
    for r in repos:
        sc = r['sec_counts']
        is_clean = not r['sec_findings'] and not r['lic_findings']
        row_cls = ' class="rec"' if is_clean else ''
        name_html = f'<b>{esc(r["repo"])}</b>' + (f'<br><span class="sub-id">{esc(r["tag"])}</span>' if r['tag'] else '')
        lic_td = f'<td>{len(r["lic_findings"]):,}</td>' if has_lic else ''
        ov_rows.append(
            f'<tr{row_cls}>'
            f'<td class="l wrap">{name_html}</td>'
            f'<td class="l wrap mute">{esc(r["base_os"])}</td>'
            f'<td>{r["dep_count"]:,}</td>'
            f'<td class="{"bad" if sc["Critical"] else "mute"}">{sc["Critical"]:,}</td>'
            f'<td class="{"warn" if sc["High"] else "mute"}">{sc["High"]:,}</td>'
            f'<td>{sc["Medium"]:,}</td>'
            f'<td>{sc["Low"]:,}</td>'
            f'<td class="key">{len(r["sec_findings"]):,}</td>'
            f'{lic_td}'
            '</tr>'
        )
    lic_tot_td = f'<td>{n_lic:,}</td>' if has_lic else ''
    ov_rows.append(
        '<tr class="total">'
        f'<td class="l">Total ({n_repos:,} {plural(n_repos, "repository", "repositories")})</td>'
        f'<td class="l mute">{esc(", ".join(platforms) if platforms else scanner_meta)}</td>'
        f'<td>{parsed["total_deps"]:,}</td>'
        f'<td>{sec_sev["Critical"]:,}</td>'
        f'<td>{sec_sev["High"]:,}</td>'
        f'<td>{sec_sev["Medium"]:,}</td>'
        f'<td>{sec_sev["Low"]:,}</td>'
        f'<td>{n_sec:,}</td>'
        f'{lic_tot_td}'
        '</tr>'
    )
    overview_table = f'<table class="t fixed">{ov_cols}{ov_head}<tbody>{"".join(ov_rows)}</tbody></table>'

    # Detailed findings grouped by repository
    repo_blocks = []
    for idx, r in enumerate(repos, 1):
        sc = r['sec_counts']
        meta_bits = []
        if r['tag']:
            meta_bits.append(f'Tag: <b>{esc(r["tag"])}</b>')
        if r['base_os'] and r['base_os'] != '—':
            meta_bits.append(f'Base OS: {esc(r["base_os"])}')
        if r['platform']:
            meta_bits.append(f'Platform: {esc(r["platform"])}')
        meta_line_1 = ' · '.join(meta_bits)
        meta_line_2 = (
            f'Dependencies tested: <b>{r["dep_count"]:,}</b> · '
            f'Security: <b>{len(r["sec_findings"]):,}</b> '
            f'({sc["Critical"]:,} Critical, {sc["High"]:,} High, {sc["Medium"]:,} Medium, {sc["Low"]:,} Low)'
        )
        if has_lic:
            meta_line_2 += f' · License: <b>{len(r["lic_findings"]):,}</b>'

        head_html = (
            f'<div class="grp-head">'
            f'<h2>{idx}. {esc(r["repo"])}</h2>'
            + (f'<p class="sub">{meta_line_1}</p>' if meta_line_1 else '')
            + f'<p class="sub">{meta_line_2}</p>'
            f'</div>'
        )

        parts = [head_html]
        if not r['sec_findings'] and not r['lic_findings']:
            parts.append(
                f'<div class="callout ok-box"><b>Clean scan — zero findings.</b> '
                f'Tested {r["dep_count"]:,} dependencies in <code>{esc(r["full_ref"])}</code> with no reported vulnerabilities'
                + (' or license policy issues.' if has_lic else '.')
                + '</div>'
            )
        else:
            if r['sec_findings']:
                parts.append(
                    f'<h3 class="tbl-cap">Security vulnerabilities — {len(r["sec_findings"]):,} unique '
                    f'({r["raw_sec_paths"]:,} dependency {plural(r["raw_sec_paths"], "path")})</h3>'
                    + render_sec_table(r['sec_findings'])
                )
            if r['lic_findings']:
                parts.append(
                    f'<h3 class="tbl-cap">License policy issues — {len(r["lic_findings"]):,} unique '
                    f'({r["raw_lic_paths"]:,} dependency {plural(r["raw_lic_paths"], "path")})</h3>'
                    + render_lic_table(r['lic_findings'])
                )
        repo_blocks.append('<div class="target-block">' + '\n'.join(parts) + '</div>')

    # Inventory table (54 + 56 + 24 + 22 + 22 = 178mm)
    inv_rows = []
    for r in repos:
        inv_rows.append(
            '<tr>'
            f'<td class="l wrap mono">{esc(r["source_file"])}</td>'
            f'<td class="l wrap">{esc(r["repo"])}</td>'
            f'<td>{r["dep_count"]:,}</td>'
            f'<td>{len(r["sec_findings"]):,}</td>'
            f'<td>{len(r["lic_findings"]):,}</td>'
            '</tr>'
        )
    inv_table = (
        '<table class="t fixed">'
        '<colgroup><col style="width:54mm"><col style="width:56mm"><col style="width:24mm">'
        '<col style="width:22mm"><col style="width:22mm"></colgroup>'
        '<thead><tr><th class="l">Source JSON</th><th class="l">Repository</th>'
        '<th>Deps</th><th>Security</th><th>License</th></tr></thead>'
        f'<tbody>{"".join(inv_rows)}</tbody></table>'
    )

    org_row = ''
    if args.include_org and parsed['orgs_found']:
        org_row = f'<tr><th>Snyk organization</th><td>{esc(", ".join(parsed["orgs_found"]))}</td></tr>'

    tile_sec_cls = ' good' if n_sec == 0 else ''
    tile_fix_val = f'{fixable:,}'
    tile_fix_sub = f'{(fixable / n_sec * 100):.1f}% of security findings' if n_sec else 'No remediation required'
    tile_4_val = f'{n_lic:,}' if has_lic else f'{sec_sev["Critical"] + sec_sev["High"]:,}'
    tile_4_k = 'License policy issues' if has_lic else 'Critical & High'
    tile_4_n = f'{lic_sev["High"]:,} High · {lic_sev["Medium"]:,} Medium' if has_lic else f'{sec_sev["Critical"]:,} Critical · {sec_sev["High"]:,} High'

    css_href = REPORT_CSS.resolve().as_uri()
    html_doc = f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{esc(title)}</title>
  <link rel="stylesheet" href="{esc(css_href)}">
  <style>
    table.t td.wrap {{ overflow-wrap: anywhere; }}
    .mono {{ font-family: 'DejaVu Sans Mono', monospace; font-size: 6.7pt; }}
    .sev {{ display: inline-block; font-weight: 700; font-size: 6.8pt; letter-spacing: 0.02em; }}
    .sev-crit {{ color: #C81E1E; }}
    .sev-high {{ color: #B45309; }}
    .sev-med {{ color: #0066FF; }}
    .sev-low {{ color: #475569; }}
    a.adv {{ color: #0066FF; text-decoration: none; font-weight: 500; }}
    a.adv-sub {{ color: #475569; text-decoration: none; font-size: 6.5pt; }}
    .sub-id {{ color: #64748B; font-size: 6.4pt; }}
    .grp-head {{ break-inside: avoid; break-after: avoid; margin-top: 10pt; }}
    .grp-head h2 {{ text-transform: none; letter-spacing: 0.01em; font-size: 9pt; color: #00053D; margin: 10pt 0 2pt; break-after: avoid; }}
    .grp-head .sub {{ margin: 0 0 2pt; font-size: 7.4pt; break-after: avoid; }}
    h3.tbl-cap {{ font-size: 7.3pt; font-weight: 500; letter-spacing: 0.06em; text-transform: uppercase; color: #0066FF; margin: 8pt 0 4pt; break-inside: avoid; break-after: avoid; }}
    .target-block {{ margin-bottom: 12pt; }}
    .ok-box {{ background: #F0FDF4; border-left-color: #15803D; color: #1E293B; margin-top: 6pt; }}
    code {{ font-family: 'DejaVu Sans Mono', monospace; font-size: 7.3pt; }}
  </style>
</head>
<body data-title="{esc(title)}" data-footer="{esc(footer_text)}">
  <section class="cover">
    <div class="cv-main">
      <div class="cv-eyebrow">{esc(eyebrow)}</div>
      <div class="cv-title">{cover_title_html}</div>
      <div class="cv-rule"></div>
      <div class="cv-sub">{esc(subtitle)}</div>
    </div>
    <table class="cv-meta"><tr>
      <td><span>Scope</span>{n_repos:,} {plural(n_repos, "repo")} · {parsed["total_deps"]:,} deps</td>
      <td><span>Findings</span>{n_sec:,} security{f" · {n_lic:,} license" if has_lic else ""}</td>
      <td><span>Scanner</span>{esc(truncate(scanner_meta, 24))}</td>
      <td><span>Report date</span>{esc(report_date)}</td>
    </tr></table>
    <div class="cv-foot">neutrinos.com</div>
  </section>

  <section class="front">
    <h1 class="plain">Document information</h1>
    <table class="kv">
      <tr><th>Document</th><td>{esc(title)}</td></tr>
      <tr><th>Scope</th><td>{n_repos:,} {plural(n_repos, "repository", "repositories")} ({parsed["total_deps"]:,} dependencies tested, {clean_repos:,} clean)</td></tr>
      {f'<tr><th>Target platform</th><td>{esc(", ".join(platforms))}</td></tr>' if platforms else ''}
      <tr><th>Scanned by</th><td>{esc(", ".join(scanners))}</td></tr>
      {org_row}
      <tr><th>Findings summary</th><td>{n_sec:,} unique security ({parsed["total_raw_sec"]:,} paths){f" · {n_lic:,} unique license ({parsed['total_raw_lic']:,} paths)" if has_lic else ""}</td></tr>
      <tr><th>Deduplication &amp; filter</th><td>Dedupe: {esc(args.dedupe)} per repository · Min severity: {esc(args.min_severity.capitalize())}</td></tr>
      <tr><th>Report date</th><td>{esc(report_date)}</td></tr>
    </table>
    <h1 class="plain" style="margin-top:26pt">Contents</h1>
    <ol class="toc">
      <li><a href="#s1"><span class="tn">1</span>Executive summary</a></li>
      <li><a href="#s2"><span class="tn">2</span>Consolidated repository overview</a></li>
      <li><a href="#s3"><span class="tn">3</span>Detailed findings by repository ({n_repos:,})</a></li>
      <li><a href="#s4"><span class="tn">4</span>Method and definitions</a></li>
    </ol>
  </section>

  <section class="sec">
    <h1 id="s1"><span class="num">1</span>Executive summary</h1>
    <p class="lead">{esc(lead_para)}</p>
    <div class="tiles" style="margin:10pt 0 10pt">
      <div class="tile"><div class="v">{n_repos:,}</div><div class="k">Repositories</div><div class="n">{clean_repos:,} clean · {parsed["total_deps"]:,} deps</div></div>
      <div class="tile{tile_sec_cls}"><div class="v">{n_sec:,}</div><div class="k">Security findings</div><div class="n">{sec_sev["Critical"]:,} crit · {sec_sev["High"]:,} high · {sec_sev["Medium"]:,} med · {sec_sev["Low"]:,} low</div></div>
      <div class="tile"><div class="v">{tile_4_val}</div><div class="k">{esc(tile_4_k)}</div><div class="n">{esc(tile_4_n)}</div></div>
      <div class="tile"><div class="v">{tile_fix_val}</div><div class="k">Fixes listed</div><div class="n">{esc(tile_fix_sub)}</div></div>
    </div>
    {cards_html}
    <h2>Security severity distribution</h2>
    {hbars_html}
    {charts_html}
  </section>

  <section class="sec">
    <h1 id="s2"><span class="num">2</span>Consolidated repository overview</h1>
    <p class="sub">Unique per-repository findings deduplicated by Snyk Advisory ID, package name, and version across OS and application targets. Highlighted rows indicate clean scans.</p>
    {overview_table}
  </section>

  <section class="sec">
    <h1 id="s3"><span class="num">3</span>Detailed findings by repository ({n_repos:,})</h1>
    {"".join(repo_blocks)}
  </section>

  <section class="sec">
    <h1 id="s4"><span class="num">4</span>Method and definitions</h1>
    <div class="rules" style="margin-top:8pt">
      <div><b>Deduplication &amp; path counts</b>Findings are deduplicated per repository using mode <code>{esc(args.dedupe)}</code> across all OS and nested application dependency graphs; collapsed dependency path counts are shown in each advisory cell.</div>
      <div><b>Scoring &amp; advisories</b>Scores reflect Snyk's reported primary CVSS score for each finding. Advisory links point to NVD (CVE), GitHub Security Advisories (GHSA), and canonical Snyk vulnerability pages (<code>security.snyk.io/vuln/&lt;ID&gt;</code>).</div>
    </div>
    <h2>Source Snyk JSON inventory</h2>
    {inv_table}
  </section>
</body>
</html>
'''
    return html_doc, title


def build_expected_figures(parsed, title):
    repos = parsed['repos']
    sec = parsed['sec_findings']
    lic = parsed['lic_findings']
    sec_sev = Counter(x['severity'] for x in sec)

    expected = [
        title,
        f'{len(repos):,}',
        f'{parsed["total_deps"]:,}',
        f'{len(sec):,}',
        f'{sec_sev["Critical"]:,}',
        f'{sec_sev["High"]:,}',
        f'{sec_sev["Medium"]:,}',
        f'{sec_sev["Low"]:,}',
    ]
    if lic:
        expected.append(f'{len(lic):,}')
    for r in repos:
        expected.append(r['repo'])
        expected.append(f'{r["dep_count"]:,}')
        expected.append(f'{len(r["sec_findings"]):,}')
    for f in sec:
        expected.append(f['package'])
        expected.append(f['version'])
        if f['score'] is not None:
            expected.append(f['score_str'])
        if f['cves']:
            expected.append(f['cves'][0])
        expected.append(f['id'])
    for f in lic:
        expected.append(f['license'])
        expected.append(f['package'])

    seen = set()
    uniq = []
    for item in expected:
        if item and item != '—' and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def write_csv_export(parsed, csv_path):
    Path(csv_path).parent.mkdir(parents=True, exist_ok=True)
    fields = [
        'repository', 'tag', 'finding_type', 'layer', 'ecosystem', 'severity', 'score',
        'package_name', 'package_version', 'fix_version', 'advisory_id', 'cves',
        'license', 'dependency_paths', 'advisory_links', 'scanned_by',
    ]
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for item in parsed['sec_findings']:
            w.writerow({
                'repository': item['repo'],
                'tag': item['tag'],
                'finding_type': 'security',
                'layer': item['layer'],
                'ecosystem': item['ecosystem'],
                'severity': item['severity'],
                'score': '' if item['score'] is None else item['score_str'],
                'package_name': item['package'],
                'package_version': item['version'],
                'fix_version': item['fix_str'],
                'advisory_id': item['id'],
                'cves': '; '.join(item['cves']),
                'license': '',
                'dependency_paths': item['paths'],
                'advisory_links': ' | '.join(item['all_urls']),
                'scanned_by': item['scanner'],
            })
        for item in parsed['lic_findings']:
            w.writerow({
                'repository': item['repo'],
                'tag': item['tag'],
                'finding_type': 'license',
                'layer': item['layer'],
                'ecosystem': item['ecosystem'],
                'severity': item['severity'],
                'score': '',
                'package_name': item['package'],
                'package_version': item['version'],
                'fix_version': 'N/A',
                'advisory_id': item['id'],
                'cves': '',
                'license': item['license'],
                'dependency_paths': item['paths'],
                'advisory_links': ' | '.join(item['all_urls']),
                'scanned_by': item['scanner'],
            })


def check_poppins():
    try:
        out = subprocess.run(['fc-list'], capture_output=True, text=True, check=False).stdout
        return 'poppins' in out.lower()
    except FileNotFoundError:
        return False


def get_pdf_page_count(pdf_path):
    out = subprocess.run(['pdfinfo', str(pdf_path)], capture_output=True, text=True, check=True).stdout
    m = re.search(r'^Pages:\s+(\d+)', out, re.MULTILINE)
    return int(m.group(1)) if m else 0


def verify_exclusions_in_pdf(pdf_path, terms):
    if not terms:
        return
    txt = subprocess.run(['pdftotext', str(pdf_path), '-'], capture_output=True, text=True, check=True).stdout
    leaks = [t for t in terms if t and re.search(re.escape(t), txt, re.IGNORECASE)]
    if leaks:
        raise RuntimeError(f'Excluded/omitted term(s) still present in PDF: {", ".join(leaks)}')


def main():
    parser = argparse.ArgumentParser(description='Generate a Neutrinos-branded PDF report from Snyk CLI JSON outputs.')
    parser.add_argument('inputs', nargs='+', help='Snyk JSON file(s) or directories')
    parser.add_argument('-o', '--output', help='Output PDF path (default: Neutrinos - <Title>.pdf)')
    parser.add_argument('--title', help='Report title')
    parser.add_argument('--subtitle', help='One-line cover subtitle (max ~72 chars)')
    parser.add_argument('--eyebrow', help='Cover eyebrow label')
    parser.add_argument('--date', help='Report date string (default: today)')
    parser.add_argument('--scanner', help='Override Scanned By label')
    parser.add_argument('--scanner-version', help='Optional Snyk CLI version to append to scanner label')
    parser.add_argument('--dedupe', choices=['exact', 'id', 'none'], default='exact', help='Per-repository deduplication mode')
    parser.add_argument('--min-severity', choices=['critical', 'high', 'medium', 'low'], default='low', help='Minimum security severity')
    parser.add_argument('--no-licenses', action='store_true', help='Omit license policy issues')
    parser.add_argument('--include-org', action='store_true', help='Include Snyk org slug in document info')
    parser.add_argument('--exclude', action='append', default=[], help='Internal term to redact and verify absent (repeatable)')
    parser.add_argument('--csv', help='Optional consolidated CSV output path')
    parser.add_argument('--preview-dir', help='Optional directory to render preview PNGs / 2x2 contact sheets')
    parser.add_argument('--work-dir', help='Keep intermediate report.html and expected.json in this directory')
    parser.add_argument('--no-verify', action='store_true', help='Skip check_figures.py verification')
    args = parser.parse_args()

    today = datetime.date.today()
    report_date = args.date or f'{today.day} {today.strftime("%B %Y")}'

    file_docs, skipped = discover_snyk_files(args.inputs)
    parsed = parse_snyk_inputs(file_docs, args)
    html_doc, resolved_title = build_html(parsed, args, report_date)

    safe_title = re.sub(r'[\\/:*?"<>|]+', '-', resolved_title).strip()
    output_pdf = Path(args.output).expanduser().resolve() if args.output else Path(f'Neutrinos - {safe_title}.pdf').resolve()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    tmp_dir = None
    if args.work_dir:
        work = Path(args.work_dir).expanduser().resolve()
        work.mkdir(parents=True, exist_ok=True)
    else:
        tmp_dir = tempfile.mkdtemp(prefix='neutrinos-snyk-')
        work = Path(tmp_dir)

    try:
        html_path = work / 'report.html'
        expected_path = work / 'expected.json'
        html_path.write_text(html_doc, encoding='utf-8')

        if args.csv:
            write_csv_export(parsed, args.csv)

        wp = subprocess.run(['weasyprint', str(html_path), str(output_pdf)], capture_output=True, text=True)
        if wp.returncode != 0:
            sys.stderr.write(wp.stderr)
            sys.exit(wp.returncode)
        if wp.stderr.strip():
            sys.stderr.write(f'WeasyPrint notices:\n{wp.stderr.strip()}\n')

        leak_terms = list(args.exclude)
        if not args.include_org:
            leak_terms.extend(parsed['orgs_found'])
        verify_exclusions_in_pdf(output_pdf, leak_terms)

        verified_msg = 'skipped (--no-verify)'
        if not args.no_verify:
            expected = build_expected_figures(parsed, resolved_title)
            expected_path.write_text(json.dumps(expected, indent=2, ensure_ascii=False), encoding='utf-8')
            chk = subprocess.run(
                [sys.executable, str(CHECK_FIGURES), str(output_pdf), str(expected_path)],
                capture_output=True,
                text=True,
            )
            verified_msg = chk.stdout.strip()
            if chk.returncode != 0:
                sys.stderr.write(f'Figure verification failed:\n{chk.stdout}\n{chk.stderr}\n')
                sys.exit(chk.returncode)

        if args.preview_dir:
            prev_dir = Path(args.preview_dir).expanduser().resolve()
            subprocess.run(
                [sys.executable, str(RENDER_PREVIEW), str(output_pdf), str(prev_dir)],
                check=True,
            )

        pages = get_pdf_page_count(output_pdf)
        has_poppins = check_poppins()
        size_kb = output_pdf.stat().st_size / 1024
        total_rows = len(parsed['sec_findings']) + len(parsed['lic_findings'])

        print('\n--- Neutrinos Snyk JSON PDF Summary ---')
        print(f'PDF:        {output_pdf} ({pages} pages, {size_kb:.1f} KB)')
        if args.csv:
            print(f'CSV:        {Path(args.csv).expanduser().resolve()} ({total_rows:,} rows)')
        print(f'Sources:    {len(file_docs)} Snyk JSON file(s), {len(parsed["repos"])} repositories ({parsed["total_deps"]:,} deps)')
        if skipped:
            print(f'Skipped:    {len(skipped)} non-Snyk JSON file(s): {", ".join(skipped[:5])}')
        print(f'Findings:   {len(parsed["sec_findings"]):,} security ({parsed["total_raw_sec"]:,} paths), {len(parsed["lic_findings"]):,} license ({parsed["total_raw_lic"]:,} paths)')
        print(f'Verified:   {verified_msg}')
        print(f'Date:       {report_date}')
        print(f'Font:       {"Poppins installed" if has_poppins else "Poppins missing (fell back to DejaVu Sans / sans-serif)"}')
        if args.exclude:
            print(f'Redacted:   {", ".join(args.exclude)} (verified 0 PDF matches)')
        if not args.include_org and parsed['orgs_found']:
            print(f'Omitted:    Snyk org slug(s) ({", ".join(parsed["orgs_found"])}) — verified 0 PDF matches')
        if not args.scanner_version:
            print('Omitted:    Local Snyk CLI version (pass --scanner-version to include)')
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir)


if __name__ == '__main__':
    main()
