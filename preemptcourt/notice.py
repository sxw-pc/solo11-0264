"""Simulated notice routing and tenant receipt acknowledgments."""
from .store import one

SCHEMA = '''
CREATE TABLE IF NOT EXISTS notice_contacts (tenant TEXT PRIMARY KEY, recipient TEXT, revision INTEGER);
CREATE TABLE IF NOT EXISTS case_notices (
    id TEXT PRIMARY KEY, case_id TEXT, status_seen TEXT, tenant TEXT, recipient TEXT,
    sent_at INTEGER, ack_at INTEGER, UNIQUE(case_id,status_seen)
);
'''


def handle(db, command):
    operation = command['op']
    if operation == 'contact':
        current = one(db, 'SELECT * FROM notice_contacts WHERE tenant=?', (command['tenant'],))
        if not command.get('recipient') or (current and command['revision'] <= current['revision']):
            return {'decision': 'contact_denied'}
        db.execute('INSERT INTO notice_contacts VALUES(?,?,?) ON CONFLICT(tenant) DO UPDATE '
                   'SET recipient=excluded.recipient,revision=excluded.revision',
                   (command['tenant'], command['recipient'], command['revision']))
        return {'decision': 'contact_recorded'}
    if operation == 'send':
        case = one(db, 'SELECT * FROM preemption_cases WHERE id=?', (command['case'],))
        if not case:
            return {'decision': 'notice_denied'}
        guard = one(db, 'SELECT * FROM service_guards WHERE id=?', (case['guard_id'],))
        contact = one(db, 'SELECT * FROM notice_contacts WHERE tenant=?', (guard['tenant'],))
        if not contact:
            return {'decision': 'notice_contact_missing'}
        if one(db, 'SELECT id FROM case_notices WHERE id=? OR (case_id=? AND status_seen=?)',
               (command['id'], case['id'], case['status'])):
            return {'decision': 'notice_already_sent'}
        db.execute('INSERT INTO case_notices VALUES(?,?,?,?,?,?,NULL)',
                   (command['id'], case['id'], case['status'], guard['tenant'],
                    contact['recipient'], command['at']))
        return {'decision': 'notice_sent', 'recipient': contact['recipient'], 'status': case['status']}
    if operation == 'ack':
        notice = one(db, 'SELECT * FROM case_notices WHERE id=?', (command['id'],))
        if not notice or notice['ack_at'] is not None or command['at'] < notice['sent_at'] or (
            notice['recipient'] != command['recipient']
        ):
            return {'decision': 'notice_ack_denied'}
        db.execute('UPDATE case_notices SET ack_at=? WHERE id=?', (command['at'], notice['id']))
        return {'decision': 'notice_acknowledged'}
    return {'decision': 'unknown_operation'}
