"""Resolve an installed program against concrete providers in synthetic slots.

Only artifacts physically occupying a package slot are providers: a published
artifact that was never installed cannot satisfy an ABI.  An optional explicit
binding pins an ABI to one provider slot; a binding is re-validated against the
current occupancy on every resolution and goes stale as soon as that slot no
longer carries the ABI.
"""
import json

from .store import many

SCHEMA = """
CREATE TABLE IF NOT EXISTS loader_bindings(abi TEXT PRIMARY KEY, provider_slot TEXT NOT NULL, updated_event TEXT NOT NULL);
"""


def installed_rows(db):
    return many(db, 'SELECT slot,artifact,provides,requires FROM package_slots JOIN package_artifacts USING(artifact) ORDER BY slot')


def current_bindings(db):
    return {row['abi']: row['provider_slot']
            for row in many(db, 'SELECT abi,provider_slot FROM loader_bindings ORDER BY abi')}


def set_binding(db, abi, provider_slot, event_id):
    db.execute('INSERT INTO loader_bindings VALUES(?,?,?) ON CONFLICT(abi) DO UPDATE SET provider_slot=excluded.provider_slot, updated_event=excluded.updated_event',
               (abi, provider_slot, event_id))


def drop_binding(db, abi):
    return db.execute('DELETE FROM loader_bindings WHERE abi=?', (abi,)).rowcount


def _maps(rows):
    providers = {}
    by_slot = {}
    for row in rows:
        by_slot[row['slot']] = row
        for token in json.loads(row['provides']):
            providers.setdefault(token, []).append(row['slot'])
    return providers, by_slot


def resolve_rows(rows, root_slot, bindings=None):
    """Pure resolution over explicit occupancy rows; never caches a chain."""
    bindings = bindings or {}
    providers, by_slot = _maps(rows)
    root = by_slot.get(root_slot)
    if root is None:
        return {'decision': 'program_missing', 'slot': root_slot}
    for abi, slot in bindings.items():
        installed = by_slot.get(slot)
        if installed is None or abi not in json.loads(installed['provides']):
            return {'decision': 'program_binding_stale', 'abi': abi, 'provider_slot': slot}
    colors = {slot: 0 for slot in by_slot}
    chain = []
    colors[root_slot] = 1
    stack = [(root_slot, iter(json.loads(root['requires'])))]
    while stack:
        consumer, pending = stack[-1]
        abi = next(pending, None)
        if abi is None:
            colors[consumer] = 2
            stack.pop()
            continue
        choices = sorted(providers.get(abi, []))
        if abi in bindings:
            chosen = bindings[abi]
            if chosen not in choices:
                return {'decision': 'program_binding_stale', 'abi': abi, 'provider_slot': chosen}
        elif not choices:
            return {'decision': 'program_abi_missing', 'slot': consumer, 'abi': abi, 'providers': []}
        elif len(choices) > 1:
            return {'decision': 'program_abi_ambiguous', 'slot': consumer, 'abi': abi, 'providers': choices}
        else:
            chosen = choices[0]
        chain.append({'consumer': consumer, 'abi': abi, 'provider': chosen})
        if colors[chosen] == 1:
            return {'decision': 'program_abi_cycle', 'slot': consumer, 'abi': abi,
                    'cycle': [name for name, _ in stack] + [chosen]}
        if colors[chosen] == 0:
            colors[chosen] = 1
            stack.append((chosen, iter(json.loads(by_slot[chosen]['requires']))))
    return {'decision': 'program_loadable', 'artifact': root['artifact'], 'bindings': chain}


def chain_exists(rows, root_slot):
    """Whether ANY complete acyclic provider chain exists (planner only).

    Ambiguity is acceptable here because the administrator may pin one provider
    with an explicit binding inside the slot step that creates the ambiguity.
    """
    providers, by_slot = _maps(rows)
    if root_slot not in by_slot:
        return False

    def works(slot, on_stack):
        if slot in on_stack:
            return False
        stack = on_stack | {slot}
        for abi in json.loads(by_slot[slot]['requires']):
            choices = providers.get(abi, [])
            if not any(works(provider, stack) for provider in choices):
                return False
        return True

    return works(root_slot, frozenset())


def handle(db, command):
    if command['op'] != 'resolve':
        return {'decision': 'unknown_operation'}
    slot = command.get('slot')
    if not isinstance(slot, str) or not slot:
        return {'decision': 'program_missing', 'slot': slot}
    return resolve_rows(installed_rows(db), slot, current_bindings(db))
