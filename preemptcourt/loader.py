"""Resolve an installed program against concrete providers in synthetic slots."""
import json

from .store import many

SCHEMA = ''


def handle(db, command):
    if command['op'] != 'resolve':
        return {'decision': 'unknown_operation'}
    slot = command.get('slot')
    rows = many(db, 'SELECT slot,artifact,provides,requires FROM package_slots JOIN package_artifacts USING(artifact) ORDER BY slot')
    root = next((row for row in rows if row['slot'] == slot), None)
    if not root:
        return {'decision': 'program_missing'}
    providers = {}
    for row in rows:
        for token in json.loads(row['provides']):
            providers.setdefault(token, []).append(row)
    pending = [root]
    seen = {slot}
    bindings = []
    while pending:
        consumer = pending.pop()
        for token in json.loads(consumer['requires']):
            choices = providers.get(token, [])
            if len(choices) != 1:
                return {'decision': 'program_abi_missing' if not choices else 'program_abi_ambiguous',
                        'slot': consumer['slot'], 'abi': token, 'providers': [row['slot'] for row in choices]}
            selected = choices[0]
            bindings.append({'consumer': consumer['slot'], 'abi': token, 'provider': selected['slot']})
            if selected['slot'] not in seen:
                pending.append(selected)
                seen.add(selected['slot'])
    return {'decision': 'program_loadable', 'artifact': root['artifact'], 'bindings': bindings}
