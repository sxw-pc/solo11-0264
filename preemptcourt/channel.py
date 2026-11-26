"""Bounded durable FIFOs for synthetic pipeline tasks."""
from .store import one

SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_channels(id TEXT PRIMARY KEY, capacity INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pipeline_frames(seq INTEGER PRIMARY KEY, channel TEXT NOT NULL, data TEXT NOT NULL,
    FOREIGN KEY(channel) REFERENCES pipeline_channels(id));
"""


def inspect(db, channel):
    row = one(db, 'SELECT capacity FROM pipeline_channels WHERE id=?', (channel,))
    if row:
        row['used'] = one(db, 'SELECT COUNT(*) AS n FROM pipeline_frames WHERE channel=?', (channel,))['n']
    return row


def front(db, channel):
    return one(db, 'SELECT seq,data FROM pipeline_frames WHERE channel=? ORDER BY seq LIMIT 1', (channel,))


def push(db, channel, data):
    db.execute('INSERT INTO pipeline_frames(channel,data) VALUES(?,?)', (channel, data))


def pop(db, seq):
    db.execute('DELETE FROM pipeline_frames WHERE seq=?', (seq,))


def handle(db, command):
    operation, name = command.get('op'), command.get('channel')
    if not isinstance(name, str) or not name:
        return {'decision': 'channel_denied'}
    row = inspect(db, name)
    if operation == 'create':
        capacity = command.get('capacity')
        if row or type(capacity) is not int or not 0 < capacity < 2**31:
            return {'decision': 'channel_denied'}
        db.execute('INSERT INTO pipeline_channels VALUES(?,?)', (name, capacity))
        return {'decision': 'channel_created', 'capacity': capacity}
    if not row:
        return {'decision': 'channel_missing'}
    if operation == 'push':
        data = command.get('data')
        if not isinstance(data, str):
            return {'decision': 'channel_denied'}
        if row['used'] == row['capacity']:
            return {'decision': 'channel_full'}
        push(db, name, data)
        return {'decision': 'frame_enqueued'}
    if operation == 'pop':
        frame = front(db, name)
        if not frame:
            return {'decision': 'channel_empty'}
        pop(db, frame['seq'])
        return {'decision': 'frame_dequeued', 'data': frame['data']}
    if operation == 'status':
        return {'decision': 'channel_status', **row}
    return {'decision': 'unknown_operation'}
