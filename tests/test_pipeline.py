import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from preemptcourt import store


class PipelineTests(unittest.TestCase):
    def test_both_stages_block_until_output_releases_slot(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pipe.sqlite'
            db = store.connect(path)
            try:
                def fixture(name):
                    steps = json.loads(Path(f'fixtures/{name}.json').read_text(encoding='utf-8'))
                    return [store.act(db, name.split('_')[0], step) for step in steps]

                fixture('channel_full')
                self.assertEqual(fixture('stage_backpressure'), [{'decision': 'stage_backpressure'}] * 2)
                self.assertEqual(fixture('channel_drain'), [{'decision': 'frame_dequeued', 'data': 'B'}])
                self.assertEqual(fixture('stage_after_drain'), [{'decision': 'stage_moved', 'data': 'left:A'}])
                self.assertEqual(fixture('stage_after_drain'), [{'decision': 'stage_moved', 'data': 'left:A'}])
            finally:
                db.close()
            self.assertEqual(store.replay(path), {'decisions': 8, 'verified': True, 'issues': []})

    def test_fifo_verifies_capacity_and_order(self):
        db = store.connect(':memory:')
        try:
            def send(event_id, operation, **fields):
                return store.act(db, 'channel', dict(event_id=str(event_id), op=operation, channel='q', **fields))

            send(1, 'create', capacity=2)
            send(2, 'push', data='a')
            send(3, 'push', data='b')
            self.assertEqual(send(4, 'push', data='c')['decision'], 'channel_full')
            self.assertEqual(send(5, 'pop')['data'], 'a')
            self.assertEqual(send(6, 'pop')['data'], 'b')
            self.assertEqual(send(7, 'pop')['decision'], 'channel_empty')
        finally:
            db.close()
