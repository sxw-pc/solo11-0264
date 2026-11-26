"""Run a transform from one FIFO into a distinct output FIFO."""
from . import channel

SCHEMA = ''


def handle(db, command):
    if command.get('op') != 'move':
        return {'decision': 'unknown_operation'}
    source, target, output_prefix = (command.get(key) for key in ('source', 'target', 'prefix'))
    if any(not isinstance(value, str) for value in (source, target, output_prefix)) or source == target:
        return {'decision': 'stage_denied'}
    entry, exit = channel.inspect(db, source), channel.inspect(db, target)
    if not entry or not exit:
        return {'decision': 'stage_denied'}
    frame = channel.front(db, source)
    if not frame:
        return {'decision': 'stage_no_input'}
    if exit['used'] == exit['capacity']:
        return {'decision': 'stage_backpressure'}
    data = output_prefix + frame['data']
    channel.push(db, target, data)
    channel.pop(db, frame['seq'])
    return {'decision': 'stage_moved', 'data': data}
