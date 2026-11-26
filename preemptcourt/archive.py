"""Retain case evidence through a closed operational review."""
from .store import one

SCHEMA = '''
CREATE TABLE IF NOT EXISTS case_archives (
    id TEXT PRIMARY KEY, case_id TEXT UNIQUE, owner TEXT, opened_at INTEGER,
    retain_until INTEGER, evidence TEXT, state TEXT
);
'''


def handle(db, command):
    import json

    operation = command['op']
    archive = one(db, 'SELECT * FROM case_archives WHERE id=?', (command['id'],))
    if operation == 'read':
        if not archive or archive['state'] != 'retained':
            return {'decision': 'archive_unavailable'}
        return {'decision': 'archive_retained', 'evidence': json.loads(archive['evidence'])}
    if operation == 'expire':
        if not archive or archive['state'] != 'retained' or command['at'] < archive['retain_until']:
            return {'decision': 'archive_expiry_denied'}
        db.execute("UPDATE case_archives SET state='expired',evidence=NULL WHERE id=?", (archive['id'],))
        return {'decision': 'archive_expired'}
    if operation != 'retain':
        return {'decision': 'unknown_operation'}
    case = one(db, 'SELECT * FROM preemption_cases WHERE id=?', (command['case'],))
    if not case or case['status'] not in ('executed', 'rolled_back') or not command.get('owner'):
        return {'decision': 'archive_denied'}
    if command['retain_until'] <= command['at'] or archive or one(
        db, 'SELECT id FROM case_archives WHERE case_id=?', (case['id'],)
    ):
        return {'decision': 'archive_denied'}
    evidence = {'case': case}
    if case['status'] == 'executed':
        window = one(db, 'SELECT * FROM loss_windows WHERE case_id=? ORDER BY rowid LIMIT 1', (case['id'],))
        if not window or window['status'] != 'restored':
            return {'decision': 'case_still_under_restoration'}
        evidence['window'] = window
    db.execute('INSERT INTO case_archives VALUES(?,?,?,?,?,?,?)', (
        command['id'], case['id'], command['owner'], command['at'], command['retain_until'],
        json.dumps(evidence, ensure_ascii=False, sort_keys=True), 'retained',
    ))
    return {'decision': 'archive_retained'}
