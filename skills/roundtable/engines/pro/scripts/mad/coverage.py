"""Mechanical material coverage. Semantic relevance remains an independent verification duty."""
import os
import re
from . import common


def _quoted(quote, body):
    """摘录的各段在快照里依次出现；和核对引文一样，放过大小写和格式记号的差别。"""
    from . import quotes
    for fold, demark, _ in quotes.LEVELS:
        text, pos = quotes.normalize(body, fold, demark)[0], 0
        parts = [quotes.normalize(x, fold, demark)[0] for x in quotes.ELLIPSIS_RE.split(quote) if x.strip()]
        for part in parts:
            pos = text.find(part, pos)
            if pos < 0:
                break
            pos += len(part)
        else:
            if parts and all(parts):
                return True
    return False


def coverage(run_dir, ledger):
    from . import judge
    ev, claims = judge._ledger_rows(ledger)
    available = set()
    jdir = os.path.join(run_dir, 'judge-input', 'sources')
    if os.path.isdir(jdir):
        for name in os.listdir(jdir):
            text = common.read(os.path.join(jdir, name), '') or ''
            head, sep, body = text.partition('\n\n')
            match = re.search(r'对应台账 (E\d+[a-z]?)', head)
            if not match or not sep or not body.strip():
                continue
            eid = match.group(1)
            # A locator is required, not merely an arbitrary nonempty file.
            loc = re.search(r'定位摘录：(.+)', head)
            if loc and _quoted(loc.group(1), body):
                available.add(eid)
    grades = {}
    for eid, cells in ev.items():
        grade = next((c for c in cells if c.startswith('等级')), '')
        match = re.match(r'等级\s*([ABC])(?![A-Za-z])', grade)
        unverified = any('未核验' in c for c in cells if c.startswith(('等级', '核验')))
        if match and not unverified:
            grades[eid] = match.group(1)
    out = {}
    for kid, cells in claims.items():
        if '事实' not in judge._types(cells) or not any(re.match(r'关键度\s*高', c) for c in cells):
            continue
        sup = judge._ids_after(cells, '支持', 'E') or set()
        opp = judge._ids_after(cells, '反对', 'E') or set()
        valid = sup & grades.keys()
        critical = {e for e in opp if grades.get(e) in ('A', 'B')}
        missing = sorted(critical - available)
        supported = bool(valid & available)
        # An opposition-only claim can have complete materials, but never
        # count that as evidence *for* the claim.
        out[kid] = {'support': sorted(sup), 'valid_support': sorted(valid),
                    'critical_opposition': sorted(critical),
                    'covered': sorted((valid | critical) & available), 'missing': missing,
                    'support_covered': supported, 'opposition_covered': not missing,
                    'complete': (supported or (not valid and bool(critical))) and not missing}
    return out


def frozen_errors(data, ledger):
    from . import judge
    evidence_rows, claim_rows = judge._ledger_rows(ledger)
    ids = {'K': set(claim_rows), 'E': set(evidence_rows)}
    errors = []
    for c in data.get('claims', []):
        for k in [c['id']] + c.get('premises', []):
            if k not in ids['K']:
                errors.append(f'{k} 不在冻结台账里')
        evidence = c.get('evidence', [])
        if not isinstance(evidence, list) or not all(isinstance(e, str) for e in evidence):
            errors.append(f"{c['id']} evidence 应是 E# 列表")
        else:
            errors += [f'{e} 不在冻结台账里' for e in evidence if e not in ids['E']]
    for opt in data.get('options', []):
        errors += [f'{k} 不在冻结台账里' for k in opt.get('necessary', []) if k not in ids['K']]
    for ob in data.get('objections', []):
        errors += [f'{k} 不在冻结台账里' for k in ob.get('affects', []) if k not in ids['K']]
        # Descriptive ledger labels are valid targets; explicit K/E IDs must close.
        target = ob.get('target', '')
        for ref in re.findall(r'(?<![A-Za-z0-9_])[KE]\d+[a-z]?(?![A-Za-z0-9_])', target):
            if ref not in ids[ref[0]]:
                errors.append(f'{ref} 不在冻结台账里')
    for mf in data.get('must_fix', []):
        errors += [f'{e} 不在冻结台账里' for e in mf.get('evidence', []) if e not in ids['E']]
    return sorted(set(errors))
