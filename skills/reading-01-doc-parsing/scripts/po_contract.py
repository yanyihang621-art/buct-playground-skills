"""Read a case's output_contract without guessing what a field means.

v4 mapped field names by regular expression ("page", "table", "text" ...), which
filled values the case never asked for and left real questions empty. v5 keeps the
contract as the only source of field meaning:

  role = "structural"  the field is a parsed artefact the script can produce verbatim
                       (full text, blocks, tables, formulas, ...).
  role = "judgement"   everything else: an answer from the agent, with evidence.

Two contract shapes are supported:

  * JSON-schema style: {"properties": {...}, "required": [...]} — field type and
    description come from `properties`, requiredness from `required`. A field that
    `properties` declares but `required` does not name is optional.
  * list style: {"fields": [ {"name": ..., "type": ..., "required": ...}, "answer" ]}

Any declaration that cannot be read is reported in `warnings` instead of being
dropped: a dropped field would silently make the case look complete.
"""
from __future__ import annotations

import json
import re

STRUCTURAL_NAMES = {
    'text', 'markdown', 'plain_text', 'document_text', 'full_text',
    'blocks', 'sections', 'paragraphs', 'reading_order',
    'tables', 'formulas', 'figures', 'figure_captions',
    'references', 'references_json', 'layout',
}
JUDGEMENT_NAMES = {
    'answer', 'answers', 'evidence', 'citation', 'citations', 'page', 'pages',
    'page_number', 'table_number', 'value', 'result', 'conclusion', 'summary_answer',
    'missing', 'missing_information', 'uncertainty', 'confidence',
}

MISSING_KINDS = ('no_such_object', 'not_reported', 'parse_failure')
LIST_KEYS = ('fields', 'required_fields', 'outputs', 'schema')


def _warn(warnings, kind, detail, field=None):
    warnings.append({'kind': kind, 'field': field, 'detail': detail})


def _usable_name(value):
    return isinstance(value, str) and bool(value.strip())


def _role(name, ftype, desc):
    """Classify a contract field as structural artefact or agent judgement."""
    normalized_name = name.strip().lower()
    if normalized_name in JUDGEMENT_NAMES:
        return 'judgement'
    if ftype in ('evidence', 'answer', 'missing_information', 'citation'):
        return 'judgement'
    if normalized_name in STRUCTURAL_NAMES and not re.search(
        r'\b(per|for each|of the|answer|cite)\b', desc or '', re.I
    ):
        return 'structural'
    return 'judgement'


def _default_type(name):
    """Infer default contract type when none is declared."""
    if name == 'evidence':
        return 'evidence'
    if 'missing' in name:
        return 'missing_information'
    return 'text'


def _spec_fields(spec):
    """Return (type, description) from a property spec, or (None, None) if unreadable."""
    if isinstance(spec, str):
        return spec.strip().lower(), ''
    if isinstance(spec, dict):
        ftype = spec.get('type') or spec.get('format') or ''
        desc = spec.get('description') or spec.get('desc') or spec.get('meaning') or ''
        if isinstance(ftype, (list, dict)):
            ftype = ''
        return str(ftype).strip().lower(), str(desc)
    return None, None


def parse_contract(case):
    """Parse output_contract metadata without guessing unstated field semantics."""
    contract = (
        case.get('output_contract')
        or case.get('outputContract')
        or case.get('contract')
        or {}
    )
    warnings = []
    fields = []
    seen_names = set()

    def register_field(field_name, is_required, field_type, field_desc, origin):
        clean_name = field_name.strip()
        if clean_name in seen_names:
            _warn(warnings, 'duplicate_field', f'{clean_name!r} declared more than once', clean_name)
            return
        seen_names.add(clean_name)
        resolved_type = field_type or _default_type(clean_name)
        fields.append({
            'name': clean_name,
            'required': bool(is_required),
            'type': resolved_type,
            'description': field_desc or '',
            'role': _role(clean_name, resolved_type, field_desc),
        })

    if isinstance(contract, dict) and isinstance(contract.get('properties'), dict):
        props = contract['properties']
        required_spec = contract.get('required')
        required_names = set()
        if isinstance(required_spec, list):
            for entry in required_spec:
                if _usable_name(entry):
                    required_names.add(entry.strip())
                else:
                    _warn(warnings, 'unrecognised_declaration',
                          f'"required" entry {entry!r} is not a field name')
        elif isinstance(required_spec, dict):
            required_names = {k for k, v in required_spec.items() if v and _usable_name(k)}
        elif required_spec is not None:
            _warn(warnings, 'unrecognised_declaration',
                  f'"required" has unsupported shape {type(required_spec).__name__}')
        for prop_name, prop_spec in props.items():
            ftype, desc = _spec_fields(prop_spec)
            if not _usable_name(prop_name):
                _warn(warnings, 'unrecognised_declaration',
                      f'property name {prop_name!r} cannot be used as a field name')
                continue
            if ftype is None:
                _warn(warnings, 'unrecognised_declaration',
                      f'property {prop_name!r} has a spec that is neither object nor string')
                ftype, desc = '', ''
            register_field(prop_name, prop_name.strip() in required_names, ftype, desc, 'properties')
        for missing_name in sorted(required_names - {n.strip() for n in props}):
            _warn(warnings, 'required_without_property',
                  f'{missing_name!r} is required but not declared in properties', missing_name)
    else:
        raw_items = []
        if isinstance(contract, list):
            raw_items = list(contract)
        elif isinstance(contract, dict):
            for key in LIST_KEYS:
                val = contract.get(key)
                if isinstance(val, list):
                    raw_items = val
                    break
                if isinstance(val, dict):
                    raw_items = [dict(v, name=k) if isinstance(v, dict) else {'name': k, 'type': str(v)}
                                 for k, v in val.items()]
                    break
        if not raw_items:
            for key in ('output_fields', 'expected_output', 'answer_fields'):
                val = case.get(key)
                if isinstance(val, list):
                    raw_items = val
                    break
                if isinstance(val, dict):
                    raw_items = [{'name': k, 'type': str(v)} for k, v in val.items()]
                    break
        if contract not in ({}, [], None) and not raw_items:
            _warn(warnings, 'unrecognised_contract',
                  f'output_contract has an unsupported shape: {json.dumps(contract, ensure_ascii=False)[:120]}')
        for item in raw_items:
            if isinstance(item, str):
                if _usable_name(item):
                    register_field(item, True, '', '', 'list')
                else:
                    _warn(warnings, 'unrecognised_declaration', f'empty field name {item!r}')
            elif isinstance(item, dict):
                item_name = item.get('name') or item.get('field') or item.get('id') or item.get('key')
                if not _usable_name(item_name):
                    _warn(warnings, 'unrecognised_declaration',
                          f'field declaration without a usable name: '
                          f'{json.dumps(item, ensure_ascii=False)[:100]}')
                    continue
                ftype, desc = _spec_fields(item)
                required = item.get('required')
                register_field(item_name, True if required is None else bool(required), ftype or '',
                               desc or '', 'list')
            else:
                _warn(warnings, 'unrecognised_declaration',
                      f'field declaration of type {type(item).__name__}: {item!r}')

    return {
        'declared': contract,
        'fields': fields,
        'warnings': warnings,
        'coverage_complete': not warnings,
    }


def pending(contract):
    return [f['name'] for f in contract['fields'] if f['required']]


def describe_field(f):
    return {
        'field': f['name'],
        'required': f['required'],
        'role': f['role'],
        'type': f['type'],
        'description': f['description'],
    }
