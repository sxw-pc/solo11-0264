"""Maintain published synthetic artifacts and their installed slots offline."""
import json

from .store import one

SCHEMA = """
CREATE TABLE IF NOT EXISTS package_artifacts(artifact TEXT PRIMARY KEY, provides TEXT NOT NULL, requires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS package_slots(slot TEXT PRIMARY KEY, artifact TEXT NOT NULL REFERENCES package_artifacts(artifact));
"""


def is_name(value):
    return isinstance(value, str) and bool(value)


def tokens(values):
    return isinstance(values, list) and all(is_name(value) for value in values) and len(set(values)) == len(values)


def publish(db, command):
    artifact, provides, requires = (command.get(key) for key in ('artifact', 'provides', 'requires'))
    if not is_name(artifact) or not tokens(provides) or not tokens(requires):
        return {'decision': 'package_denied'}
    if one(db, 'SELECT 1 FROM package_artifacts WHERE artifact=?', (artifact,)):
        return {'decision': 'package_exists'}
    db.execute('INSERT INTO package_artifacts VALUES(?,?,?)', (artifact, json.dumps(sorted(provides)), json.dumps(sorted(requires))))
    return {'decision': 'package_published', 'artifact': artifact}


def install(db, command):
    slot, artifact = (command.get(key) for key in ('slot', 'artifact'))
    if not is_name(slot) or not is_name(artifact):
        return {'decision': 'package_denied'}
    if not one(db, 'SELECT 1 FROM package_artifacts WHERE artifact=?', (artifact,)):
        return {'decision': 'package_missing'}
    db.execute('INSERT INTO package_slots VALUES(?,?) ON CONFLICT(slot) DO UPDATE SET artifact=excluded.artifact', (slot, artifact))
    return {'decision': 'package_installed', 'slot': slot, 'artifact': artifact}


def handle(db, command):
    operation = command['op']
    if operation == 'publish':
        return publish(db, command)
    if operation == 'install':
        return install(db, command)
    if operation == 'remove' and is_name(command.get('slot')):
        changed = db.execute('DELETE FROM package_slots WHERE slot=?', (command['slot'],)).rowcount
        return {'decision': 'package_removed' if changed else 'slot_empty', 'slot': command['slot']}
    return {'decision': 'unknown_operation'}
