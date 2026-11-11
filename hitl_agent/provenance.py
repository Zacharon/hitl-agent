"""Conservative source display, never an authorization signal."""
import json


def approval_provenance(store, row):
    observations = store.observations(row.run_id)
    outputs = [o for o in observations if o['kind'] == 'model_output']
    snapshot = outputs[-1].get('input_snapshot') if outputs else None
    lines = ['PROVENANCE (untrusted; matches are not proof of causation)']
    if snapshot is None:
        return '\n'.join(lines + ['Source snapshot unavailable (legacy or direct dispatch).'])
    sources = [('user input', snapshot['task'])]
    sources += [('stored note', n) for n in snapshot['memory_untrusted']]
    sources += [('tool output', o) for o in snapshot['observations'] if o['kind'] == 'result']
    for key, value in row.args.items():
        needle = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
        matches = [label for label, data in sources if needle and needle in (data if isinstance(data, str) else json.dumps(data, sort_keys=True))]
        lines.append(json.dumps({'argument': key, 'origin': 'model text', 'exact_value_matches': sorted(set(matches)), 'causal_origin': 'unknown'}, ensure_ascii=True))
    lines.append('Full input snapshot at proposal time (escaped, untruncated):')
    lines.append(json.dumps(snapshot, sort_keys=True, ensure_ascii=True))
    return '\n'.join(lines)
