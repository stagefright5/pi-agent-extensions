#!/usr/bin/env python3
"""Deterministic OASIS SARIF 2.1.0 -> Neutrinos formal PDF report generator.

Parses one or more .sarif / .sarif.json files (or directories of them), builds
HTML styled with assets/report.css, renders the PDF with WeasyPrint, verifies
figures with scripts/check_figures.py, checks --exclude redactions via pdftotext,
and optionally generates contact-sheet previews via scripts/render_preview.py.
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
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
ASSETS_DIR = SKILL_DIR / 'assets'
SCRIPTS_DIR = SKILL_DIR / 'scripts'
REPORT_CSS = ASSETS_DIR / 'report.css'
CHECK_FIGURES = SCRIPTS_DIR / 'check_figures.py'
RENDER_PREVIEW = SCRIPTS_DIR / 'render_preview.py'

SEV_ORDER = ['Critical', 'High', 'Medium', 'Low', 'Note']
SEV_RANK = {name: idx for idx, name in enumerate(SEV_ORDER)}
SEV_COLOR = {
    'Critical': '#C81E1E',
    'High': '#B45309',
    'Medium': '#0066FF',
    'Low': '#64748B',
    'Note': '#94A3B8',
}
CHART_PALETTE = ['#0066FF', '#00053D', '#7FB2FF', '#94A3B8', '#1863DC', '#CBD5E1']

CVE_RE = re.compile(r'\bCVE-\d{4}-\d{4,7}\b', re.IGNORECASE)
CWE_RE = re.compile(r'(?:external/cwe/)?cwe[-_:\s]*0*(\d+)\b', re.IGNORECASE)
URL_RE = re.compile(r'https?://[^\s<>"\'\)\]]+')
HOME_PATH_RE = re.compile(r'^(?:file://)?(?:/Users/[^/]+/|/home/[^/]+/|C:\\Users\\[^\\]+\\)', re.IGNORECASE)


def esc(text):
    return html.escape(str(text or ''), quote=True)


def clean_ws(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def truncate(text, limit):
    text = clean_ws(text)
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip(' ,;:-') + '…'


def apply_exclusions(text, excludes):
    if not text or not excludes:
        return text
    out = str(text)
    for term in excludes:
        if not term:
            continue
        out = re.sub(re.escape(term), '[redacted]', out, flags=re.IGNORECASE)
    return out


def strip_local_prefix(path_str, keep_abs=False):
    if not path_str:
        return ''
    s = str(path_str).strip()
    if s.startswith('file://'):
        s = urllib.parse.unquote(s[7:])
    if not keep_abs:
        s = HOME_PATH_RE.sub('', s)
        s = s.lstrip('/') if s.startswith('/workspace/') else s
        if s.startswith('workspace/'):
            s = s[len('workspace/'):]
    return s


def discover_sarif_files(inputs):
    found = []
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            candidates = sorted(
                f for f in p.rglob('*')
                if f.is_file() and (f.name.lower().endswith('.sarif') or f.name.lower().endswith('.sarif.json'))
            )
            found.extend(candidates)
        elif p.is_file():
            found.append(p)
        else:
            raise FileNotFoundError(f'Input path not found: {raw}')
    # Deduplicate preserving order
    seen = set()
    unique = []
    for f in found:
        if f not in seen:
            seen.add(f)
            unique.append(f)
    if not unique:
        raise ValueError('No .sarif or .sarif.json files found in inputs.')
    return unique


def parse_float(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    m = re.search(r'(\d+(?:\.\d+)?)', str(val))
    return float(m.group(1)) if m else None


def map_severity_word(word):
    if not word:
        return None
    w = str(word).strip().lower()
    if w in ('critical', 'crit'):
        return 'Critical'
    if w in ('high', 'error', 'severe'):
        return 'High'
    if w in ('medium', 'moderate', 'med', 'warning', 'warn'):
        return 'Medium'
    if w in ('low', 'minor'):
        return 'Low'
    if w in ('note', 'info', 'informational', 'none', 'recommendation'):
        return 'Note'
    return None


def score_to_severity(score):
    if score is None:
        return None
    if score >= 9.0:
        return 'Critical'
    if score >= 7.0:
        return 'High'
    if score >= 4.0:
        return 'Medium'
    if score > 0.0:
        return 'Low'
    return 'Note'


def extract_rule_lookup(run):
    driver = (run.get('tool') or {}).get('driver') or {}
    extensions = (run.get('tool') or {}).get('extensions') or []

    by_id = {}
    driver_rules = driver.get('rules') or []
    for r in driver_rules:
        if isinstance(r, dict) and r.get('id'):
            by_id[r['id']] = r

    ext_rules_lists = []
    for ext in extensions:
        rules = (ext or {}).get('rules') or []
        ext_rules_lists.append(rules)
        for r in rules:
            if isinstance(r, dict) and r.get('id') and r['id'] not in by_id:
                by_id[r['id']] = r

    return driver, driver_rules, ext_rules_lists, by_id


def lookup_rule(result, driver_rules, ext_rules_lists, by_id):
    rule_ref = result.get('rule') or {}
    rule_id = result.get('ruleId') or rule_ref.get('id') or ''
    if rule_id and rule_id in by_id:
        return by_id[rule_id], rule_id

    tc = rule_ref.get('toolComponent') or {}
    tc_index = tc.get('index')
    r_index = rule_ref.get('index')
    if r_index is None:
        r_index = result.get('ruleIndex')

    if isinstance(r_index, int) and r_index >= 0:
        if isinstance(tc_index, int) and 0 <= tc_index < len(ext_rules_lists):
            if r_index < len(ext_rules_lists[tc_index]):
                r = ext_rules_lists[tc_index][r_index]
                return r, rule_id or r.get('id', '')
        elif r_index < len(driver_rules):
            r = driver_rules[r_index]
            return r, rule_id or r.get('id', '')

    return {}, rule_id or 'unknown-rule'


def resolve_message(result, rule, driver):
    msg = result.get('message') or {}
    text = msg.get('text') or msg.get('markdown') or ''
    if not text and msg.get('id'):
        mid = msg['id']
        template = (
            ((rule.get('messageStrings') or {}).get(mid) or {}).get('text')
            or ((driver.get('globalMessageStrings') or {}).get(mid) or {}).get('text')
            or ''
        )
        args = msg.get('arguments') or []
        if template:
            def repl(m):
                idx = int(m.group(1))
                return str(args[idx]) if idx < len(args) else m.group(0)
            text = re.sub(r'\{(\d+)\}', repl, template)
    if not text:
        text = (rule.get('shortDescription') or {}).get('text') or (rule.get('fullDescription') or {}).get('text') or rule.get('name') or ''
    return clean_ws(text)


def extract_target_name(run, file_path, keep_abs=False):
    props = run.get('properties') or {}
    for key in ('target', 'imageName', 'image', 'artifactName', 'repository', 'projectName', 'targetName'):
        val = props.get(key)
        if isinstance(val, str) and val.strip():
            return strip_local_prefix(val.strip(), keep_abs=keep_abs)

    vcp = run.get('versionControlProvenance') or []
    if vcp and isinstance(vcp[0], dict):
        repo = vcp[0].get('repositoryUri')
        if isinstance(repo, str) and repo.strip():
            repo = repo.strip().rstrip('/')
            repo = re.sub(r'^https?://', '', repo)
            repo = re.sub(r'\.git$', '', repo)
            return repo

    auto = run.get('automationDetails') or {}
    auto_id = auto.get('id') or (auto.get('description') or {}).get('text')
    if isinstance(auto_id, str) and auto_id.strip():
        aid = auto_id.strip().strip('/')
        # Clean Snyk Container automation IDs like:
        # Snyk/Container/docker-image|registry/repo/name/0/2026-12-08T10:45:16.332Z
        m_snyk = re.match(r'^Snyk/[^/]+/docker-image\|(.+?)(?:/\d+/\d{4}-\d{2}-\d{2}T[^/]+)?$', aid)
        if m_snyk:
            return m_snyk.group(1).strip('/')
        m_ts = re.match(r'^Snyk/[^/]+/(.+?)(?:/\d+/\d{4}-\d{2}-\d{2}T[^/]+)?$', aid)
        if m_ts:
            return m_ts.group(1).strip('/')
        return aid

    stem = file_path.name
    for suf in ('.sarif.json', '.sarif', '.json'):
        if stem.lower().endswith(suf):
            stem = stem[:-len(suf)]
            break
    return stem or file_path.name


def parse_purl(val):
    """Extract (package_name, version) from a Package URL like pkg:npm/%40scope/pkg@1.2.3."""
    if not val or not str(val).startswith('pkg:'):
        return '', ''
    body = str(val)[4:].split('?', 1)[0].split('#', 1)[0]
    parts = body.split('/', 1)
    if len(parts) < 2:
        return '', ''
    rest = urllib.parse.unquote(parts[1])
    if '@' in rest:
        pkg, ver = rest.rsplit('@', 1)
        return pkg, ver
    return rest, ''


def split_pkg_at_ver(token):
    """Split 'pkg@1.2.3' or scoped '@scope/pkg@1.2.3' into (pkg, ver)."""
    token = str(token or '').strip()
    if not token or ' ' in token:
        return '', ''
    if token.startswith('@'):
        # Scoped package must have a second '@' separating the version
        if token.count('@') >= 2:
            pkg, ver = token.rsplit('@', 1)
            if pkg and ver:
                return pkg, ver
        return '', ''
    if '@' in token:
        pkg, ver = token.rsplit('@', 1)
        if pkg and ver:
            return pkg, ver
    return '', ''


def extract_fixes_from_sarif(result, vuln_pkg=''):
    """Extract fix versions from OASIS SARIF result.fixes[]."""
    versions = []
    for fix_obj in result.get('fixes') or []:
        if not isinstance(fix_obj, dict):
            continue
        desc = clean_ws((fix_obj.get('description') or {}).get('text') or '')
        if desc:
            m = re.search(r'(?:Upgrade|Update)\s+to\s+(.+)$', desc, re.IGNORECASE)
            if m:
                target = m.group(1).strip().rstrip('.')
                f_pkg, ver = split_pkg_at_ver(target)
                if f_pkg and ver:
                    val = ver if (not vuln_pkg or f_pkg.lower() == vuln_pkg.lower()) else f'{f_pkg}@{ver}'
                else:
                    val = target
                if val and val not in versions:
                    versions.append(val)
        for ch in fix_obj.get('artifactChanges') or []:
            for rep in (ch or {}).get('replacements') or []:
                ins = clean_ws(((rep or {}).get('insertedContent') or {}).get('text') or '')
                if ins:
                    f_pkg, ver = split_pkg_at_ver(ins)
                    if f_pkg and ver:
                        val = ver if (not vuln_pkg or f_pkg.lower() == vuln_pkg.lower()) else f'{f_pkg}@{ver}'
                    else:
                        val = ins
                    if val and val not in versions:
                        versions.append(val)
    return ', '.join(versions)


def extract_sca_fields(result, rule, msg_text):
    r_props = result.get('properties') or {}
    rule_props = rule.get('properties') or {}
    help_text = (rule.get('help') or {}).get('markdown') or (rule.get('help') or {}).get('text') or ''
    full_desc = (rule.get('fullDescription') or {}).get('text') or ''
    combined_text = f'{msg_text}\n{help_text}'

    pkg = ''
    ver = ''
    fix = ''

    for src in (r_props, rule_props):
        if not pkg:
            for k in ('packageName', 'pkgName', 'package', 'affectedPackage', 'dependency'):
                if isinstance(src.get(k), str) and src[k].strip():
                    pkg = src[k].strip()
                    break
        if not ver:
            for k in ('packageVersion', 'installedVersion', 'version', 'affectedVersion'):
                if isinstance(src.get(k), str) and src[k].strip():
                    ver = src[k].strip()
                    break
        if not fix:
            for k in ('fixedVersion', 'fixedIn', 'fixVersion', 'patchedVersion'):
                v = src.get(k)
                if isinstance(v, list):
                    vals = [str(x).strip() for x in v if str(x).strip()]
                    if vals:
                        fix = ', '.join(vals)
                        break
                elif isinstance(v, str) and v.strip():
                    fix = v.strip()
                    break

    # Check logicalLocations for PURLs or pkg@ver (including scoped @scope/pkg@ver)
    if not pkg:
        for loc in result.get('locations') or []:
            for lloc in loc.get('logicalLocations') or []:
                fqn = lloc.get('fullyQualifiedName') or lloc.get('name') or ''
                if fqn.startswith('pkg:'):
                    p_pkg, p_ver = parse_purl(fqn)
                    pkg = pkg or p_pkg
                    ver = ver or p_ver
                    break
                else:
                    p_pkg, p_ver = split_pkg_at_ver(fqn)
                    if p_pkg:
                        pkg = pkg or p_pkg
                        ver = ver or p_ver
                        break

    # Check rule.fullDescription like "(CVE-2026-15195) @scope/pkg@14.0.1"
    if not pkg and full_desc:
        for tok in full_desc.split():
            p_pkg, p_ver = split_pkg_at_ver(tok.strip('()[].,;'))
            if p_pkg:
                pkg = p_pkg
                ver = ver or p_ver
                break

    # Check standard OASIS SARIF result.fixes[] (now that pkg is known, keep parent pkg name if different)
    if not fix:
        fix = extract_fixes_from_sarif(result, pkg)

    # Fallback regexes for Trivy / Snyk container SARIF messages
    if not pkg:
        m = re.search(r'(?:^|\n|\|)\s*Package\s*:\s*([^\n|,]+)', combined_text, re.IGNORECASE)
        if m:
            pkg = m.group(1).strip()
    if not ver:
        m = re.search(r'(?:^|\n|\|)\s*(?:Installed|Current|Package)\s+Version\s*:\s*([^\n|,]+)', combined_text, re.IGNORECASE)
        if m:
            ver = m.group(1).strip()
    if not fix:
        m = re.search(r'(?:^|\n|\|)\s*(?:Fixed|Fix)\s*(?:Version|In)\s*:\s*([^\n|]+)', combined_text, re.IGNORECASE)
        if m:
            cand = m.group(1).strip()
            if cand and cand.lower() not in ('none', 'n/a', '-', '—'):
                fix = cand

    return pkg, ver, fix


def extract_location(result, keep_abs=False):
    locs = result.get('locations') or []
    for loc in locs:
        phys = loc.get('physicalLocation') or {}
        art = (phys.get('artifactLocation') or {}).get('uri') or ''
        art = strip_local_prefix(art, keep_abs=keep_abs)
        reg = phys.get('region') or {}
        start = reg.get('startLine')
        end = reg.get('endLine')
        if art:
            if start:
                if end and end != start:
                    return f'{art}:{start}-{end}'
                return f'{art}:{start}'
            return art
        llocs = loc.get('logicalLocations') or []
        if llocs:
            fqn = llocs[0].get('fullyQualifiedName') or llocs[0].get('name') or ''
            if fqn:
                return fqn
    return '—'


def extract_severity_and_score(result, rule):
    r_props = result.get('properties') or {}
    rule_props = rule.get('properties') or {}

    # 1. Score
    score = None
    for src in (r_props, rule_props):
        for k in ('security-severity', 'cvssv3_baseScore', 'cvssScore', 'cvss_score', 'score'):
            if k in src:
                score = parse_float(src[k])
                if score is not None:
                    break
        if score is not None:
            break

    # 2. Explicit severity text
    severity = None
    for src in (r_props, rule_props):
        for k in ('severity', 'problem.severity'):
            cand = map_severity_word(src.get(k))
            if cand:
                severity = cand
                break
        if severity:
            break

    # 3. Derive from score if no explicit severity (or if problem.severity was generic 'error'/'warning' while score is Critical)
    score_sev = score_to_severity(score)
    if score_sev and (severity is None or (r_props.get('severity') is None and rule_props.get('severity') is None)):
        severity = score_sev

    # 4. Tags like severity/high or shortDescription prefix ("Medium severity - ...")
    if not severity:
        tags = list(rule_props.get('tags') or []) + list(r_props.get('tags') or [])
        for t in tags:
            m = re.match(r'^severity[:/](.+)$', str(t), re.IGNORECASE)
            if m:
                cand = map_severity_word(m.group(1))
                if cand:
                    severity = cand
                    break
    if not severity:
        short_desc = clean_ws((rule.get('shortDescription') or {}).get('text') or '')
        m = re.match(r'^(Critical|High|Medium|Moderate|Low|Info|Note)\s+severity\b', short_desc, re.IGNORECASE)
        if m:
            severity = map_severity_word(m.group(1))

    # 5. Fallback to SARIF level
    if not severity:
        level = result.get('level') or ((rule.get('defaultConfiguration') or {}).get('level')) or 'warning'
        severity = {'error': 'High', 'warning': 'Medium', 'note': 'Low', 'none': 'Note'}.get(str(level).lower(), 'Medium')

    return severity, score


ADVISORY_DOMAINS = (
    'security.snyk.io', 'nvd.nist.gov', 'github.com/', 'avd.aquasec.com',
    'cve.mitre.org', 'cwe.mitre.org', 'codeql.github.com', 'semgrep.dev',
    'access.redhat.com', 'ubuntu.com/security', 'security-tracker.debian.org',
)


def extract_advisories_and_ids(result, rule, rule_id, msg_text):
    r_props = result.get('properties') or {}
    rule_props = rule.get('properties') or {}
    help_obj = rule.get('help') or {}
    help_text = (help_obj.get('markdown') or '') + '\n' + (help_obj.get('text') or '')
    full_desc = (rule.get('fullDescription') or {}).get('text') or ''

    explicit_urls = []
    for candidate in (rule.get('helpUri'), r_props.get('url'), rule_props.get('url')):
        if isinstance(candidate, str) and candidate.startswith(('http://', 'https://')):
            explicit_urls.append(candidate.strip())

    body_urls = []
    for txt in (help_text, msg_text):
        for u in URL_RE.findall(txt):
            u = u.rstrip('.,;:')
            if u not in explicit_urls and u not in body_urls:
                body_urls.append(u)

    tags = [str(t) for t in (rule_props.get('tags') or []) + (r_props.get('tags') or [])]
    blob = ' '.join([rule_id, full_desc, msg_text, help_text] + tags + explicit_urls + body_urls)

    cves = sorted(set(m.upper() for m in CVE_RE.findall(blob)))
    cwes = sorted(set(f'CWE-{int(m)}' for m in CWE_RE.findall(blob)))
    for src in (r_props, rule_props):
        for k in ('cwe', 'cwes'):
            v = src.get(k)
            if isinstance(v, str):
                for m in CWE_RE.findall(v):
                    c = f'CWE-{int(m)}'
                    if c not in cwes:
                        cwes.append(c)
            elif isinstance(v, list):
                for item in v:
                    for m in CWE_RE.findall(str(item)):
                        c = f'CWE-{int(m)}'
                        if c not in cwes:
                            cwes.append(c)
    cwes = sorted(set(cwes))

    # Derive canonical advisory URLs when helpUri is absent (e.g. Snyk Container SARIF)
    canonical_urls = []
    if rule_id.startswith('SNYK-'):
        canonical_urls.append(f'https://security.snyk.io/vuln/{rule_id}')
    if cves:
        canonical_urls.append(f'https://nvd.nist.gov/vuln/detail/{cves[0]}')

    advisory_body_urls = [u for u in body_urls if any(dom in u.lower() for dom in ADVISORY_DOMAINS)]
    other_body_urls = [u for u in body_urls if u not in advisory_body_urls]

    urls = []
    for u in explicit_urls + canonical_urls + advisory_body_urls + other_body_urls:
        if u not in urls:
            urls.append(u)

    primary_url = urls[0] if urls else ''
    return primary_url, urls, cves, cwes


def should_merge_file_runs(doc_runs, merge_mode):
    if len(doc_runs) <= 1:
        return False
    if merge_mode == 'always':
        return True
    if merge_mode == 'never':
        return False
    # auto: merge multiple runs inside one file when they share the same scanner
    # and don't declare distinct explicit run.properties targets or repo provenance
    tools = set(clean_ws(((r.get('tool') or {}).get('driver') or {}).get('name') or '') for r in doc_runs)
    if len(tools) > 1:
        return False
    explicit_targets = set()
    for r in doc_runs:
        props = r.get('properties') or {}
        for k in ('target', 'imageName', 'image', 'artifactName', 'repository', 'projectName', 'targetName'):
            if isinstance(props.get(k), str) and props[k].strip():
                explicit_targets.add(props[k].strip())
                break
        vcp = r.get('versionControlProvenance') or []
        if vcp and isinstance(vcp[0], dict) and vcp[0].get('repositoryUri'):
            explicit_targets.add(vcp[0]['repositoryUri'].strip())
    return len(explicit_targets) <= 1


def parse_sarif_inputs(files, args):
    runs_meta = []
    all_findings = []
    suppressed_total = 0
    raw_results_total = 0
    schema_versions = set()
    used_target_names = Counter()

    min_rank = SEV_RANK[args.min_severity.capitalize()]

    for fpath in files:
        with open(fpath, encoding='utf-8') as f:
            doc = json.load(f)
        if doc.get('version'):
            schema_versions.add(str(doc['version']))

        doc_runs = doc.get('runs') or []
        if not doc_runs:
            continue

        merge_this_file = should_merge_file_runs(doc_runs, args.merge_runs)
        run_groups = [doc_runs] if merge_this_file else [[r] for r in doc_runs]

        for group in run_groups:
            first_run = group[0]
            first_driver = (first_run.get('tool') or {}).get('driver') or {}
            tool_name = clean_ws(first_driver.get('name') or 'Unknown Scanner')
            tool_ver = clean_ws(first_driver.get('semanticVersion') or first_driver.get('version') or '')
            scanner_label = f'{tool_name} {tool_ver}'.strip() if (args.include_tool_version and tool_ver) else tool_name
            scanner_label = apply_exclusions(scanner_label, args.exclude)

            base_target = extract_target_name(first_run, fpath, keep_abs=args.keep_abs_paths)
            base_target = apply_exclusions(base_target, args.exclude)
            used_target_names[base_target] += 1
            if used_target_names[base_target] > 1:
                target_name = f'{base_target} ({tool_name} #{used_target_names[base_target]})'
            else:
                target_name = base_target

            run_raw = 0
            run_suppressed = 0
            run_findings = []
            seen_keys = {}

            for run in group:
                driver, driver_rules, ext_rules_lists, by_id = extract_rule_lookup(run)
                for res in run.get('results') or []:
                    suppressions = res.get('suppressions') or []
                    is_suppressed = len(suppressions) > 0
                    if is_suppressed:
                        run_suppressed += 1
                        suppressed_total += 1
                        if not args.include_suppressed:
                            continue

                    rule, rule_id = lookup_rule(res, driver_rules, ext_rules_lists, by_id)
                    if args.omit_licenses and rule_id.lower().startswith('snyk:lic:'):
                        continue

                    run_raw += 1
                    raw_results_total += 1
                    severity, score = extract_severity_and_score(res, rule)
                    if SEV_RANK[severity] > min_rank:
                        continue

                    msg_text = apply_exclusions(resolve_message(res, rule, driver), args.exclude)
                    location = apply_exclusions(extract_location(res, keep_abs=args.keep_abs_paths), args.exclude)
                    pkg, pkg_ver, fix_ver = extract_sca_fields(res, rule, msg_text)
                    pkg = apply_exclusions(pkg, args.exclude)
                    pkg_ver = apply_exclusions(pkg_ver, args.exclude)
                    fix_ver = apply_exclusions(fix_ver, args.exclude)
                    primary_url, urls, cves, cwes = extract_advisories_and_ids(res, rule, rule_id, msg_text)
                    rule_id_clean = apply_exclusions(rule_id, args.exclude)
                    rule_title = apply_exclusions(
                        clean_ws((rule.get('shortDescription') or {}).get('text') or rule.get('name') or ''),
                        args.exclude,
                    )

                    # Deduplication key
                    if args.dedupe == 'rule':
                        dkey = (target_name, rule_id_clean, pkg, pkg_ver)
                    elif args.dedupe == 'exact':
                        dkey = (target_name, rule_id_clean, f'{pkg}@{pkg_ver}' if pkg else location, msg_text[:120])
                    else:
                        dkey = None

                    if dkey is not None and dkey in seen_keys:
                        seen_keys[dkey]['occurrences'] += 1
                        if fix_ver and not seen_keys[dkey]['fix_version']:
                            seen_keys[dkey]['fix_version'] = fix_ver
                        continue

                    finding = {
                        'target': target_name,
                        'source_file': apply_exclusions(fpath.name, args.exclude),
                        'scanner': scanner_label,
                        'tool_name': tool_name,
                        'severity': severity,
                        'score': score,
                        'score_str': f'{score:.1f}' if score is not None else '—',
                        'rule_id': rule_id_clean,
                        'rule_title': rule_title,
                        'location': location,
                        'message': msg_text,
                        'package': pkg,
                        'package_version': pkg_ver,
                        'fix_version': fix_ver,
                        'primary_url': primary_url,
                        'all_urls': urls,
                        'cves': cves,
                        'cwes': cwes,
                        'suppressed': is_suppressed,
                        'occurrences': 1,
                    }
                    if dkey is not None:
                        seen_keys[dkey] = finding
                    run_findings.append(finding)

            run_findings.sort(
                key=lambda x: (
                    SEV_RANK[x['severity']],
                    -(x['score'] if x['score'] is not None else -1.0),
                    x['package'] or x['location'],
                    x['rule_id'],
                )
            )
            all_findings.extend(run_findings)

            sev_counts = Counter(f['severity'] for f in run_findings)
            sca_hits = sum(1 for f in run_findings if f['package'])
            detected_mode = 'sca' if (run_findings and sca_hits / len(run_findings) >= 0.5) else 'sast'

            runs_meta.append({
                'target': target_name,
                'source_file': apply_exclusions(fpath.name, args.exclude),
                'scanner': scanner_label,
                'tool_name': tool_name,
                'merged_runs': len(group),
                'raw_count': run_raw,
                'unique_count': len(run_findings),
                'suppressed_count': run_suppressed,
                'sev_counts': sev_counts,
                'detected_mode': detected_mode,
                'findings': run_findings,
            })

    return {
        'runs': runs_meta,
        'findings': all_findings,
        'raw_results_total': raw_results_total,
        'suppressed_total': suppressed_total,
        'schema_versions': sorted(schema_versions) or ['2.1.0'],
    }


def make_mini_bar_svg(items, color='#0066FF', empty_label='No findings'):
    """Render a crisp inline SVG vertical bar chart (viewBox 0 0 420 178, max 12 bars)."""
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
    # Gridline at 50% and 100%
    for frac in (0.5, 1.0):
        gy = top + plot_h * (1 - frac)
        parts.append(f'<line x1="{left}" y1="{gy:.1f}" x2="{420 - right}" y2="{gy:.1f}" stroke="#E2E8F0" stroke-width="0.6" stroke-dasharray="2,2"/>')

    for i, ((lbl, val), short_lbl) in enumerate(zip(items, short_labels)):
        cx = left + slot_w * (i + 0.5)
        bh = (val / max_v) * plot_h if max_v else 0
        bx = cx - bar_w / 2
        by = top + plot_h - bh
        fill = color if isinstance(color, str) else color[i % len(color)]
        parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{max(bh, 1.5):.1f}" rx="2" fill="{fill}"/>')
        parts.append(f'<text x="{cx:.1f}" y="{by - 4:.1f}" text-anchor="middle" fill="#00053D" font-size="8.5" font-weight="600">{val:,}</text>')
        if n > 4:
            parts.append(
                f'<text x="{cx:.1f}" y="{top + plot_h + 10:.1f}" text-anchor="end" fill="#475569" font-size="7.2" '
                f'transform="rotate(-28 {cx:.1f} {top + plot_h + 10:.1f})">{esc(short_lbl)}</text>'
            )
        else:
            parts.append(f'<text x="{cx:.1f}" y="{top + plot_h + 14:.1f}" text-anchor="middle" fill="#475569" font-size="7.8">{esc(short_lbl)}</text>')

    parts.append('</svg>')
    return ''.join(parts)


def sev_badge_html(sev):
    cls = {
        'Critical': 'sev-crit',
        'High': 'sev-high',
        'Medium': 'sev-med',
        'Low': 'sev-low',
        'Note': 'sev-note',
    }.get(sev, 'sev-low')
    return f'<span class="sev {cls}">{esc(sev)}</span>'


def render_finding_rows(findings, mode):
    rows = []
    for f in findings:
        adv_bits = []
        primary_label = f['cves'][0] if f['cves'] else f['rule_id']
        if f['primary_url']:
            adv_bits.append(f'<a class="adv" href="{esc(f["primary_url"])}">{esc(primary_label)}</a>')
        else:
            adv_bits.append(f'<b>{esc(primary_label)}</b>')
        if f['cves'] and f['rule_id'] != f['cves'][0]:
            adv_bits.append(f'<span class="sub-id">{esc(f["rule_id"])}</span>')
        if f['cwes']:
            adv_bits.append(f'<span class="sub-id">{esc(", ".join(f["cwes"][:3]))}</span>')
        if f['occurrences'] > 1:
            adv_bits.append(f'<span class="sub-id">{f["occurrences"]:,} occurrences</span>')
        adv_html = '<br>'.join(adv_bits)

        if mode == 'sca':
            pkg_cell = esc(f['package'] or f['location'])
            ver_cell = esc(f['package_version'] or '—')
            fix_cell = esc(f['fix_version'] or 'No fix listed')
            fix_cls = 'ok' if f['fix_version'] else 'mute'
            rows.append(
                '<tr>'
                f'<td class="l">{sev_badge_html(f["severity"])}</td>'
                f'<td class="key">{esc(f["score_str"])}</td>'
                f'<td class="l wrap">{pkg_cell}</td>'
                f'<td class="l wrap">{ver_cell}</td>'
                f'<td class="l wrap {fix_cls}">{fix_cell}</td>'
                f'<td class="l wrap">{adv_html}</td>'
                f'<td class="l wrap mute">{esc(f["scanner"])}</td>'
                '</tr>'
            )
        else:
            rule_bits = [f'<b>{esc(f["rule_id"])}</b>']
            if f['cwes']:
                rule_bits.append(f'<span class="sub-id">{esc(", ".join(f["cwes"][:2]))}</span>')
            if f['cves'] and f['cves'][0] != f['rule_id']:
                rule_bits.append(f'<span class="sub-id">{esc(f["cves"][0])}</span>')
            rule_cell = '<br>'.join(rule_bits)

            msg_excerpt = truncate(f['message'] or f['rule_title'] or '—', 190)
            msg_bits = [esc(msg_excerpt)]
            if f['primary_url']:
                link_txt = f['cves'][0] if f['cves'] else 'Advisory'
                msg_bits.append(f'<a class="adv" href="{esc(f["primary_url"])}">{esc(link_txt)}</a>')
            if f['occurrences'] > 1:
                msg_bits.append(f'<span class="sub-id">({f["occurrences"]:,} occurrences)</span>')
            msg_cell = '<br>'.join(msg_bits)

            rows.append(
                '<tr>'
                f'<td class="l">{sev_badge_html(f["severity"])}</td>'
                f'<td class="key">{esc(f["score_str"])}</td>'
                f'<td class="l wrap">{rule_cell}</td>'
                f'<td class="l wrap mono">{esc(f["location"])}</td>'
                f'<td class="l wrap">{msg_cell}</td>'
                f'<td class="l wrap mute">{esc(f["scanner"])}</td>'
                '</tr>'
            )
    return '\n'.join(rows)


def render_findings_table(findings, mode):
    if mode == 'sca':
        # 15 + 11 + 36 + 20 + 22 + 50 + 24 = 178mm
        cols = (
            '<colgroup>'
            '<col style="width:15mm"><col style="width:11mm"><col style="width:36mm">'
            '<col style="width:20mm"><col style="width:22mm"><col style="width:50mm"><col style="width:24mm">'
            '</colgroup>'
        )
        thead = (
            '<thead><tr>'
            '<th class="l">Severity</th><th>Score</th><th class="l">Package</th>'
            '<th class="l">Version</th><th class="l">Fix Version</th>'
            '<th class="l">Advisory / Rule</th><th class="l">Scanned By</th>'
            '</tr></thead>'
        )
    else:
        # 16 + 12 + 34 + 42 + 50 + 24 = 178mm
        cols = (
            '<colgroup>'
            '<col style="width:16mm"><col style="width:12mm"><col style="width:34mm">'
            '<col style="width:42mm"><col style="width:50mm"><col style="width:24mm">'
            '</colgroup>'
        )
        thead = (
            '<thead><tr>'
            '<th class="l">Severity</th><th>Score</th><th class="l">Rule / CWE</th>'
            '<th class="l">Location</th><th class="l">Finding &amp; Advisory</th><th class="l">Scanned By</th>'
            '</tr></thead>'
        )
    return f'<table class="t fixed">{cols}{thead}<tbody>{render_finding_rows(findings, mode)}</tbody></table>'


def build_html(parsed, args, report_date):
    runs = parsed['runs']
    findings = parsed['findings']
    total_findings = len(findings)
    total_targets = len(runs)
    clean_targets = sum(1 for r in runs if r['unique_count'] == 0)
    scanners = sorted(set(r['scanner'] for r in runs))
    sev_totals = Counter(f['severity'] for f in findings)
    crit_high = sev_totals['Critical'] + sev_totals['High']
    unique_rules = len(set(f['rule_id'] for f in findings))
    fixable = sum(1 for f in findings if f['fix_version'])
    has_sca = any(r['detected_mode'] == 'sca' for r in runs)

    title = args.title or ('SARIF Security Scan Report' if total_targets > 1 else f'SARIF Scan: {runs[0]["target"]}')
    title = apply_exclusions(title, args.exclude)
    if args.subtitle:
        subtitle = truncate(apply_exclusions(args.subtitle, args.exclude), 72)
    else:
        t_word = 'target' if total_targets == 1 else 'targets'
        f_word = 'finding' if total_findings == 1 else 'findings'
        subtitle = truncate(f'Consolidated SARIF analysis across {total_targets:,} {t_word} ({total_findings:,} {f_word})', 72)

    eyebrow = apply_exclusions(args.eyebrow, args.exclude)
    scanner_meta = scanners[0] if len(scanners) == 1 else f'{len(scanners)} scanners'
    footer_text = f'Neutrinos · {eyebrow} · {report_date}'

    # Build grouped sections
    toc_items = [
        ('s1', 'Executive summary'),
        ('s2', 'Target overview'),
    ]
    detail_sections = []
    sec_num = 3

    if args.group_by == 'target':
        toc_items.append((f's{sec_num}', f'Detailed findings by target ({total_targets:,})'))
        blocks = []
        for idx, r in enumerate(runs, 1):
            sc = r['sev_counts']
            mode = r['detected_mode'] if args.mode == 'auto' else args.mode
            header_html = (
                f'<div class="grp-head">'
                f'<h2>{idx}. {esc(r["target"])}</h2>'
                f'<p class="sub">Scanner: <b>{esc(r["scanner"])}</b> · '
                f'Findings: <b>{r["unique_count"]:,}</b> '
                f'(Critical {sc["Critical"]:,}, High {sc["High"]:,}, Medium {sc["Medium"]:,}, Low {sc["Low"]:,}'
                + (f', Note {sc["Note"]:,}' if sc['Note'] else '')
                + ')'
                + (f' · Suppressed: {r["suppressed_count"]:,}' if r['suppressed_count'] else '')
                + '</p></div>'
            )
            if r['unique_count'] == 0:
                body_html = (
                    f'<div class="callout ok-box"><b>Clean scan — zero active findings.</b> '
                    f'Target <code>{esc(r["target"])}</code> completed with no reported issues at severity {esc(args.min_severity.capitalize())} or above.</div>'
                )
            else:
                body_html = render_findings_table(r['findings'], mode)
            blocks.append(f'<div class="target-block">{header_html}{body_html}</div>')
        detail_sections.append((
            f's{sec_num}',
            sec_num,
            f'Detailed findings by target ({total_targets:,})',
            '\n'.join(blocks),
        ))
        sec_num += 1

    elif args.group_by == 'severity':
        toc_items.append((f's{sec_num}', 'Detailed findings by severity'))
        blocks = []
        mode = ('sca' if has_sca else 'sast') if args.mode == 'auto' else args.mode
        for sev in SEV_ORDER:
            grp = [f for f in findings if f['severity'] == sev]
            if not grp:
                continue
            blocks.append(f'<h2>{esc(sev)} severity ({len(grp):,})</h2>' + render_findings_table(grp, mode))
        if not blocks:
            blocks.append('<div class="callout ok-box"><b>Clean scan — zero active findings across all scanned targets.</b></div>')
        detail_sections.append((f's{sec_num}', sec_num, 'Detailed findings by severity', '\n'.join(blocks)))
        sec_num += 1

    else:  # rule
        toc_items.append((f's{sec_num}', f'Detailed findings by rule ({unique_rules:,})'))
        by_rule = defaultdict(list)
        for f in findings:
            by_rule[f['rule_id']].append(f)
        sorted_rules = sorted(
            by_rule.items(),
            key=lambda kv: (min(SEV_RANK[x['severity']] for x in kv[1]), -len(kv[1]), kv[0]),
        )
        mode = ('sca' if has_sca else 'sast') if args.mode == 'auto' else args.mode
        blocks = []
        for r_id, grp in sorted_rules:
            blocks.append(f'<h2>{esc(r_id)} ({len(grp):,})</h2>' + render_findings_table(grp, mode))
        if not blocks:
            blocks.append('<div class="callout ok-box"><b>Clean scan — zero active findings across all scanned targets.</b></div>')
        detail_sections.append((f's{sec_num}', sec_num, f'Detailed findings by rule ({unique_rules:,})', '\n'.join(blocks)))
        sec_num += 1

    method_id = f's{sec_num}'
    toc_items.append((method_id, 'Method and definitions'))

    # Executive summary cards & charts
    def plural(n, singular, plural_form=None):
        return singular if n == 1 else (plural_form or f'{singular}s')

    if total_findings == 0:
        lead_para = (
            f'All {total_targets:,} scanned {plural(total_targets, "target")} completed with zero active findings '
            f'from {", ".join(scanners)}.'
        )
        cards_html = (
            '<div class="card wide"><div class="big ok">0</div>'
            '<div class="body"><div class="t">Zero active security findings</div>'
            f'<div class="d">Across {total_targets:,} scanned {plural(total_targets, "target")} ({parsed["suppressed_total"]:,} suppressed).</div></div></div>'
        )
    else:
        top_target = max(runs, key=lambda r: (r['sev_counts']['Critical'], r['sev_counts']['High'], r['unique_count']))
        top_rule_id, top_rule_cnt = Counter(f['rule_id'] for f in findings).most_common(1)[0]
        top_rule_targets = len(set(f['target'] for f in findings if f['rule_id'] == top_rule_id))
        top_cwe_pairs = Counter(c for f in findings for c in f['cwes']).most_common(1)
        lead_para = (
            f'Analysis of {total_targets:,} SARIF target {plural(total_targets, "run")} identified {total_findings:,} unique active '
            f'{plural(total_findings, "finding")} ({parsed["raw_results_total"]:,} raw SARIF {plural(parsed["raw_results_total"], "result")}) '
            f'across {unique_rules:,} distinct {plural(unique_rules, "rule")}, '
            f'including {sev_totals["Critical"]:,} Critical and {sev_totals["High"]:,} High severity issues.'
        )
        card_items = [
            (
                f'{top_target["unique_count"]:,}',
                f'Highest-volume target: {truncate(top_target["target"], 42)}',
                f'Recorded {top_target["sev_counts"]["Critical"]:,} Critical, {top_target["sev_counts"]["High"]:,} High, and {top_target["sev_counts"]["Medium"]:,} Medium findings.',
            ),
            (
                f'{top_rule_cnt:,}',
                f'Most frequent rule: {truncate(top_rule_id, 38)}',
                f'Triggered across {top_rule_targets:,} {plural(top_rule_targets, "target")}.',
            ),
            (
                f'{clean_targets:,}',
                'Clean targets with zero findings',
                f'Out of {total_targets:,} total target {plural(total_targets, "run")} scanned.',
            ),
            (
                f'{fixable:,}' if has_sca else (f'{top_cwe_pairs[0][1]:,}' if top_cwe_pairs else f'{parsed["suppressed_total"]:,}'),
                'Findings with listed fix version' if has_sca else (f'Most frequent CWE: {top_cwe_pairs[0][0]}' if top_cwe_pairs else 'Suppressed SARIF results'),
                (
                    f'Represents {(fixable / total_findings * 100):.1f}% of active findings.'
                    if has_sca
                    else (
                        f'Tagged on {top_cwe_pairs[0][1]:,} active {plural(top_cwe_pairs[0][1], "finding")}.'
                        if top_cwe_pairs
                        else 'Excluded from active tables unless --include-suppressed is enabled.'
                    )
                ),
            ),
        ]
        cards_html = '<div class="cards">' + ''.join(
            f'<div class="card"><div class="big">{esc(b)}</div><div class="body"><div class="t">{esc(t)}</div><div class="d">{esc(d)}</div></div></div>'
            for b, t, d in card_items
        ) + '</div>'

    # Severity horizontal bars
    max_sev = max([sev_totals[s] for s in SEV_ORDER] or [1]) or 1
    hbar_rows = []
    for s in SEV_ORDER:
        cnt = sev_totals[s]
        if s == 'Note' and cnt == 0:
            continue
        pct = (cnt / max_sev * 100) if cnt else 0
        hbar_rows.append(
            f'<tr><td class="hl">{esc(s)}</td>'
            f'<td><div class="track"><div class="fill" style="width:{pct:.1f}%;background:{SEV_COLOR[s]};opacity:0.22"></div>'
            f'<span class="val">{cnt:,}</span></div></td></tr>'
        )
    hbars_html = '<table class="hbars">' + ''.join(hbar_rows) + '</table>'

    # Mini charts (Top targets + Top rules)
    top_targets_data = [
        (r['target'].split('/')[-1], r['unique_count'])
        for r in sorted(runs, key=lambda x: (-x['unique_count'], x['target']))[:12]
        if r['unique_count'] > 0
    ]
    top_rules_data = Counter(f['rule_id'] for f in findings).most_common(12)
    charts_html = (
        '<div class="mini-grid">'
        f'<div class="mini"><h4>Findings by target (top 12)</h4>{make_mini_bar_svg(top_targets_data, CHART_PALETTE[0], "All targets clean")}</div>'
        f'<div class="mini"><h4>Top triggered rules (top 12)</h4>{make_mini_bar_svg(top_rules_data, CHART_PALETTE[1], "No rules triggered")}</div>'
        '</div>'
        '<div class="legend">'
        f'<span><i style="background:{CHART_PALETTE[0]}"></i>Active findings per target</span>'
        f'<span><i style="background:{CHART_PALETTE[1]}"></i>Occurrences per SARIF rule</span>'
        '</div>'
    )

    # Overview table (sum = 178mm)
    show_note_col = sev_totals['Note'] > 0
    if show_note_col:
        # 56 + 34 + 14*5 + 18 = 178mm
        ov_cols = (
            '<colgroup><col style="width:56mm"><col style="width:34mm">'
            '<col style="width:14mm"><col style="width:14mm"><col style="width:14mm">'
            '<col style="width:14mm"><col style="width:14mm"><col style="width:18mm"></colgroup>'
        )
        ov_head = '<thead><tr><th class="l">Target</th><th class="l">Scanner</th><th>Crit</th><th>High</th><th>Med</th><th>Low</th><th>Note</th><th>Total</th></tr></thead>'
    else:
        # 62 + 36 + 15*4 + 20 = 178mm
        ov_cols = (
            '<colgroup><col style="width:62mm"><col style="width:36mm">'
            '<col style="width:15mm"><col style="width:15mm"><col style="width:15mm">'
            '<col style="width:15mm"><col style="width:20mm"></colgroup>'
        )
        ov_head = '<thead><tr><th class="l">Target</th><th class="l">Scanner</th><th>Crit</th><th>High</th><th>Med</th><th>Low</th><th>Total</th></tr></thead>'

    ov_rows = []
    for r in runs:
        sc = r['sev_counts']
        row_cls = ' class="rec"' if r['unique_count'] == 0 else ''
        note_td = f'<td>{sc["Note"]:,}</td>' if show_note_col else ''
        ov_rows.append(
            f'<tr{row_cls}>'
            f'<td class="l wrap"><b>{esc(r["target"])}</b></td>'
            f'<td class="l wrap mute">{esc(r["scanner"])}</td>'
            f'<td class="{"bad" if sc["Critical"] else "mute"}">{sc["Critical"]:,}</td>'
            f'<td class="{"warn" if sc["High"] else "mute"}">{sc["High"]:,}</td>'
            f'<td>{sc["Medium"]:,}</td>'
            f'<td>{sc["Low"]:,}</td>'
            f'{note_td}'
            f'<td class="key">{r["unique_count"]:,}</td>'
            '</tr>'
        )
    note_tot_td = f'<td>{sev_totals["Note"]:,}</td>' if show_note_col else ''
    ov_rows.append(
        '<tr class="total">'
        f'<td class="l">Total ({total_targets:,} target runs)</td>'
        f'<td class="l mute">{esc(scanner_meta)}</td>'
        f'<td>{sev_totals["Critical"]:,}</td>'
        f'<td>{sev_totals["High"]:,}</td>'
        f'<td>{sev_totals["Medium"]:,}</td>'
        f'<td>{sev_totals["Low"]:,}</td>'
        f'{note_tot_td}'
        f'<td>{total_findings:,}</td>'
        '</tr>'
    )
    overview_table = f'<table class="t fixed">{ov_cols}{ov_head}<tbody>{"".join(ov_rows)}</tbody></table>'

    # Input inventory table (56 + 48 + 34 + 20 + 20 = 178mm)
    inv_rows = []
    for r in runs:
        inv_rows.append(
            '<tr>'
            f'<td class="l wrap mono">{esc(r["source_file"])}</td>'
            f'<td class="l wrap">{esc(r["target"])}</td>'
            f'<td class="l wrap mute">{esc(r["scanner"])}</td>'
            f'<td>{r["unique_count"]:,}</td>'
            f'<td>{r["suppressed_count"]:,}</td>'
            '</tr>'
        )
    inv_table = (
        '<table class="t fixed">'
        '<colgroup><col style="width:56mm"><col style="width:48mm"><col style="width:34mm">'
        '<col style="width:20mm"><col style="width:20mm"></colgroup>'
        '<thead><tr><th class="l">SARIF File</th><th class="l">Target</th><th class="l">Scanner</th>'
        '<th>Active</th><th>Suppressed</th></tr></thead>'
        f'<tbody>{"".join(inv_rows)}</tbody></table>'
    )

    # Cover title wrapping cleanly if long
    cover_title_html = esc(title)
    if len(title) > 22 and ' ' in title:
        words = title.split()
        mid = max(1, len(words) // 2)
        cover_title_html = esc(' '.join(words[:mid])) + '<br>' + esc(' '.join(words[mid:]))

    toc_html = '\n'.join(
        f'<li><a href="#{tid}"><span class="tn">{i}</span>{esc(lbl)}</a></li>'
        for i, (tid, lbl) in enumerate(toc_items, 1)
    )

    detail_html = '\n'.join(
        f'<section class="sec"><h1 id="{sid}"><span class="num">{snum}</span>{esc(stitle)}</h1>{sbody}</section>'
        for sid, snum, stitle, sbody in detail_sections
    )

    tile_crit_cls = ' good' if crit_high == 0 else ''
    tile_total_cls = ' good' if total_findings == 0 else ''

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
    .sev-note {{ color: #64748B; }}
    a.adv {{ color: #0066FF; text-decoration: none; font-weight: 500; }}
    .sub-id {{ color: #64748B; font-size: 6.5pt; }}
    .grp-head {{ break-inside: avoid; break-after: avoid; margin-top: 10pt; }}
    .grp-head h2 {{ text-transform: none; letter-spacing: 0.01em; font-size: 9pt; color: #00053D; margin: 10pt 0 2pt; break-after: avoid; }}
    .grp-head .sub {{ margin: 0 0 6pt; font-size: 7.5pt; break-after: avoid; }}
    .target-block {{ margin-bottom: 10pt; }}
    .ok-box {{ background: #F0FDF4; border-left-color: #15803D; color: #1E293B; }}
    code {{ font-family: 'DejaVu Sans Mono', monospace; font-size: 7.4pt; }}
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
      <td><span>Scope</span>{total_targets:,} target run{"s" if total_targets != 1 else ""}</td>
      <td><span>Findings</span>{total_findings:,} active · {crit_high:,} crit/high</td>
      <td><span>Scanner</span>{esc(truncate(scanner_meta, 24))}</td>
      <td><span>Report date</span>{esc(report_date)}</td>
    </tr></table>
    <div class="cv-foot">neutrinos.com</div>
  </section>

  <section class="front">
    <h1 class="plain">Document information</h1>
    <table class="kv">
      <tr><th>Document</th><td>{esc(title)}</td></tr>
      <tr><th>Source format</th><td>OASIS SARIF {", ".join(parsed["schema_versions"])}</td></tr>
      <tr><th>Targets scanned</th><td>{total_targets:,} target run{"s" if total_targets != 1 else ""} ({clean_targets:,} clean)</td></tr>
      <tr><th>Scanners</th><td>{esc(", ".join(scanners))}</td></tr>
      <tr><th>Deduplication &amp; filter</th><td>Dedupe: {esc(args.dedupe)} · Min severity: {esc(args.min_severity.capitalize())} · Suppressed: {"included" if args.include_suppressed else f"omitted ({parsed['suppressed_total']:,})"}</td></tr>
      <tr><th>Report date</th><td>{esc(report_date)}</td></tr>
    </table>
    <h1 class="plain" style="margin-top:26pt">Contents</h1>
    <ol class="toc">
      {toc_html}
    </ol>
  </section>

  <section class="sec">
    <h1 id="s1"><span class="num">1</span>Executive summary</h1>
    <p class="lead">{esc(lead_para)}</p>
    <div class="tiles" style="margin:10pt 0 10pt">
      <div class="tile{tile_total_cls}"><div class="v">{total_findings:,}</div><div class="k">Active findings</div><div class="n">{parsed["raw_results_total"]:,} raw SARIF results</div></div>
      <div class="tile{tile_crit_cls}"><div class="v">{crit_high:,}</div><div class="k">Critical &amp; High</div><div class="n">{sev_totals["Critical"]:,} Critical · {sev_totals["High"]:,} High</div></div>
      <div class="tile"><div class="v">{total_targets:,}</div><div class="k">Targets scanned</div><div class="n">{clean_targets:,} with zero findings</div></div>
      <div class="tile"><div class="v">{unique_rules:,}</div><div class="k">Distinct rules</div><div class="n">{parsed["suppressed_total"]:,} suppressed results</div></div>
    </div>
    {cards_html}
    <h2>Severity distribution</h2>
    {hbars_html}
    {charts_html}
  </section>

  <section class="sec">
    <h1 id="s2"><span class="num">2</span>Target overview</h1>
    <p class="sub">Consolidated severity totals across all scanned SARIF runs. Highlighted rows indicate zero active findings.</p>
    {overview_table}
  </section>

  {detail_html}

  <section class="sec">
    <h1 id="{method_id}"><span class="num">{sec_num}</span>Method and definitions</h1>
    <div class="rules" style="margin-top:8pt">
      <div><b>Severity normalization</b>Explicit SARIF severity properties take precedence, followed by CVSS/security-severity bands (Critical ≥ 9.0, High 7.0–8.9, Medium 4.0–6.9, Low 0.1–3.9, Note 0.0), then SARIF level fallback (error → High, warning → Medium, note → Low).</div>
      <div><b>Deduplication &amp; suppressions</b>Deduplication mode is set to <code>{esc(args.dedupe)}</code> within each target run. Suppressed SARIF results are {"included" if args.include_suppressed else "excluded from active tables and tallied separately"}.</div>
    </div>
    <h2>Source SARIF inventory</h2>
    {inv_table}
  </section>
</body>
</html>
'''
    return html_doc, title


def build_expected_figures(parsed, title):
    runs = parsed['runs']
    findings = parsed['findings']
    sev_totals = Counter(f['severity'] for f in findings)

    expected = [
        title,
        f'{len(findings):,}',
        f'{len(runs):,}',
        f'{sev_totals["Critical"] + sev_totals["High"]:,}',
        f'{sev_totals["Critical"]:,}',
        f'{sev_totals["High"]:,}',
        f'{sev_totals["Medium"]:,}',
        f'{sev_totals["Low"]:,}',
    ]
    for r in runs:
        expected.append(r['target'])
        expected.append(r['scanner'])
        expected.append(f'{r["unique_count"]:,}')
    for f in findings:
        expected.append(f['rule_id'])
        if f['score'] is not None:
            expected.append(f['score_str'])
        if f['package']:
            expected.append(f['package'])
        if f['package_version']:
            expected.append(f['package_version'])
        for c in f['cves'][:1]:
            expected.append(c)

    # Deduplicate preserving order
    seen = set()
    uniq = []
    for item in expected:
        if item and item != '—' and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def write_csv_export(findings, csv_path):
    Path(csv_path).parent.mkdir(parents=True, exist_ok=True)
    fields = [
        'target', 'source_file', 'scanner', 'severity', 'score', 'rule_id',
        'cves', 'cwes', 'package', 'package_version', 'fix_version',
        'location', 'occurrences', 'primary_url', 'message',
    ]
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for item in findings:
            w.writerow({
                'target': item['target'],
                'source_file': item['source_file'],
                'scanner': item['scanner'],
                'severity': item['severity'],
                'score': '' if item['score'] is None else item['score_str'],
                'rule_id': item['rule_id'],
                'cves': '; '.join(item['cves']),
                'cwes': '; '.join(item['cwes']),
                'package': item['package'],
                'package_version': item['package_version'],
                'fix_version': item['fix_version'],
                'location': item['location'],
                'occurrences': item['occurrences'],
                'primary_url': item['primary_url'],
                'message': item['message'],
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


def verify_exclusions_in_pdf(pdf_path, excludes):
    if not excludes:
        return
    txt = subprocess.run(['pdftotext', str(pdf_path), '-'], capture_output=True, text=True, check=True).stdout
    leaks = [t for t in excludes if re.search(re.escape(t), txt, re.IGNORECASE)]
    if leaks:
        raise RuntimeError(f'Excluded term(s) still present in PDF: {", ".join(leaks)}')


def main():
    parser = argparse.ArgumentParser(description='Generate a Neutrinos-branded PDF report from SARIF 2.1.0 files.')
    parser.add_argument('inputs', nargs='+', help='SARIF file(s) (.sarif / .sarif.json) or directories')
    parser.add_argument('-o', '--output', help='Output PDF path (default: Neutrinos - <Title>.pdf)')
    parser.add_argument('--title', help='Report title')
    parser.add_argument('--subtitle', help='One-line cover subtitle (max ~72 chars)')
    parser.add_argument('--eyebrow', default='Security Scan Report', help='Cover eyebrow text')
    parser.add_argument('--date', help='Report date string (default: today, e.g. 8 December 2026)')
    parser.add_argument('--group-by', choices=['target', 'severity', 'rule'], default='target', help='Grouping for detailed findings')
    parser.add_argument('--mode', choices=['auto', 'sast', 'sca'], default='auto', help='Findings table layout mode')
    parser.add_argument('--dedupe', choices=['exact', 'rule', 'none'], default='exact', help='Deduplication mode within each target')
    parser.add_argument('--merge-runs', choices=['auto', 'always', 'never'], default='auto', help='Merge multiple runs inside one SARIF file (default: auto)')
    parser.add_argument('--omit-licenses', action='store_true', help='Omit Snyk license policy rules (snyk:lic:*)')
    parser.add_argument('--min-severity', choices=['critical', 'high', 'medium', 'low', 'note'], default='note', help='Minimum severity to include')
    parser.add_argument('--include-suppressed', action='store_true', help='Include suppressed SARIF findings')
    parser.add_argument('--include-tool-version', action='store_true', help='Include scanner version numbers')
    parser.add_argument('--keep-abs-paths', action='store_true', help='Keep local /Users/... or /home/... path prefixes')
    parser.add_argument('--exclude', action='append', default=[], help='Internal term to redact and verify absent (repeatable)')
    parser.add_argument('--csv', help='Optional consolidated CSV output path')
    parser.add_argument('--preview-dir', help='Optional directory to render preview PNGs / 2x2 contact sheets')
    parser.add_argument('--work-dir', help='Keep intermediate report.html and expected.json in this directory')
    parser.add_argument('--no-verify', action='store_true', help='Skip check_figures.py verification')
    args = parser.parse_args()

    today = datetime.date.today()
    report_date = args.date or f'{today.day} {today.strftime("%B %Y")}'

    files = discover_sarif_files(args.inputs)
    parsed = parse_sarif_inputs(files, args)
    html_doc, resolved_title = build_html(parsed, args, report_date)

    safe_title = re.sub(r'[\\/:*?"<>|]+', '-', resolved_title).strip()
    output_pdf = Path(args.output).expanduser().resolve() if args.output else Path(f'Neutrinos - {safe_title}.pdf').resolve()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    tmp_dir = None
    if args.work_dir:
        work = Path(args.work_dir).expanduser().resolve()
        work.mkdir(parents=True, exist_ok=True)
    else:
        tmp_dir = tempfile.mkdtemp(prefix='neutrinos-sarif-')
        work = Path(tmp_dir)

    try:
        html_path = work / 'report.html'
        expected_path = work / 'expected.json'
        html_path.write_text(html_doc, encoding='utf-8')

        if args.csv:
            write_csv_export(parsed['findings'], args.csv)

        wp = subprocess.run(['weasyprint', str(html_path), str(output_pdf)], capture_output=True, text=True)
        if wp.returncode != 0:
            sys.stderr.write(wp.stderr)
            sys.exit(wp.returncode)
        if wp.stderr.strip():
            sys.stderr.write(f'WeasyPrint notices:\n{wp.stderr.strip()}\n')

        verify_exclusions_in_pdf(output_pdf, args.exclude)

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

        print('\n--- Neutrinos SARIF PDF Summary ---')
        print(f'PDF:        {output_pdf} ({pages} pages, {size_kb:.1f} KB)')
        if args.csv:
            print(f'CSV:        {Path(args.csv).expanduser().resolve()} ({len(parsed["findings"]):,} rows)')
        print(f'Sources:    {len(files)} SARIF file(s), {len(parsed["runs"])} target run(s)')
        print(f'Findings:   {len(parsed["findings"]):,} active ({parsed["raw_results_total"]:,} raw), {parsed["suppressed_total"]:,} suppressed')
        print(f'Verified:   {verified_msg}')
        print(f'Date:       {report_date}')
        print(f'Font:       {"Poppins installed" if has_poppins else "Poppins missing (fell back to DejaVu Sans / sans-serif)"}')
        if args.exclude:
            print(f'Redacted:   {", ".join(args.exclude)} (verified 0 PDF matches)')
        if not args.include_tool_version:
            print('Omitted:    Scanner version strings (pass --include-tool-version to keep)')
        if not args.keep_abs_paths:
            print('Sanitized:  Local home directory path prefixes stripped from locations')
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir)


if __name__ == '__main__':
    main()
