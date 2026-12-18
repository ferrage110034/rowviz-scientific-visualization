"""Output-contract adapter for RowLedger.

The platform hands each case a real ``output_contract`` inside ``/input/case.json``.
This module reads that contract (never a self-declared copy) and maps the general
RowLedger result onto it, marking any field it cannot compute as missing instead of
fabricating a value. ``all_present`` is always recomputed from the mapping.

Two contract shapes are supported because the platform and the local harness use
different encodings of the same idea:

* mapping form  -- ``{"field": "type, description", ...}`` (platform case.json)
* required list -- ``{"required_fields": ["field", ...]}`` (harness injection)
"""
import json
from pathlib import Path


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def load_case(path):
    """Load the platform case file that carries the contract."""
    return read_json(Path(path))


def parse_contract(case):
    """Return the ordered list of required output field names.

    Accepts both supported contract encodings; returns ``[]`` when no contract is
    present so callers can fall back to the general result.
    """
    if not isinstance(case, dict):
        return []
    contract = case.get('output_contract')
    if not contract:
        return []
    if isinstance(contract, dict):
        required = contract.get('required_fields')
        if isinstance(required, list):
            return [str(x) for x in required]
        # mapping form: keys are field names; drop helper keys that are not fields
        helpers = {'required_fields', 'optional_fields', 'notes', 'description'}
        return [str(k) for k in contract.keys() if k not in helpers]
    if isinstance(contract, list):
        return [str(x) for x in contract]
    return []


# Map common contract field names onto keys already produced by run.py's general
# result, so we never recompute or invent numbers -- we only relabel verified data.
_ALIASES = {
    'analysis': 'statistics',
    'statistics': 'statistics',
    'descriptive': 'statistics',
    'descriptive_statistics': 'statistics',
    'tests': 'tests',
    'inference': 'tests',
    'models': 'models',
    'regression': 'models',
    'correlations': 'correlations',
    'quality': 'quality',
    'sources': 'sources',
    'source': 'sources',
    'uncertainty': 'uncertainty',
    'uncertainties': 'uncertainty',
    'warnings': 'warnings',
    'status': 'status',
    'change_log': 'change_record',
    'changes': 'change_record',
    'case_id': 'case_id',
    'artifacts': 'artifacts',
    'reproduction': 'reproduction',
    'software': 'software',
}


def build_result(case, base_result, extra=None):
    """Map ``base_result`` (general run output) onto the platform contract.

    ``extra`` holds already-computed values keyed by contract field name (for
    example a ``provenance`` block). Any field that is neither in ``extra`` nor
    reachable through the alias table is set to ``None`` and reported as missing;
    nothing is fabricated. ``all_present`` is computed from the coverage list.
    """
    fields = parse_contract(case)
    extra = extra or {}
    result = dict(base_result)
    result['case_id'] = case.get('case_id', result.get('case_id', 'case'))

    coverage = []
    for name in fields:
        if name in extra:
            result[name] = extra[name]
            coverage.append({'field': name, 'present': True, 'source': 'computed'})
        elif name in result:
            coverage.append({'field': name, 'present': True, 'source': 'native'})
        elif _ALIASES.get(name) in result:
            result[name] = result[_ALIASES[name]]
            coverage.append({'field': name, 'present': True,
                             'source': 'alias:' + _ALIASES[name]})
        else:
            result[name] = None
            coverage.append({'field': name, 'present': False,
                             'source': 'missing_input'})

    missing = [item['field'] for item in coverage if not item['present']]
    result['contract_coverage'] = {
        'required': fields,
        'missing': missing,
        'all_present': len(missing) == 0,  # computed, never hardcoded
        'detail': coverage,
    }
    if not fields:
        result['contract_coverage']['note'] = (
            'No output_contract found in case.json; general result kept as-is.')
    return result


def finalize(case_path, result_path, out_path=None):
    """Read the case contract, rewrite ``result.json`` to satisfy it, and write a
    separate ``contract_check.json`` coverage record next to it."""
    case = load_case(case_path)
    base = read_json(result_path)
    extra = {}
    sources = base.get('sources')
    software = base.get('software')
    if sources or software:
        extra['provenance'] = {'runner': 'RowLedger',
                               'software': software, 'sources': sources}
    final = build_result(case, base, extra=extra)
    target = Path(out_path) if out_path else Path(result_path)
    target.write_text(json.dumps(final, ensure_ascii=False, indent=2,
                                 allow_nan=False) + '\n', encoding='utf-8')
    check = target.parent / 'contract_check.json'
    check.write_text(json.dumps(final['contract_coverage'], ensure_ascii=False,
                               indent=2) + '\n', encoding='utf-8')
    return final['contract_coverage']
