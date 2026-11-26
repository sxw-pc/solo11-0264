import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from preemptcourt import store


class PackageTests(unittest.TestCase):
    def exercise(self, branch, expected):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'packages.sqlite'
            db = store.connect(path)
            try:
                for name in ['start', branch]:
                    steps = json.loads(Path(f'fixtures/packages_{name}.json').read_text(encoding='utf-8'))
                    for event in steps:
                        store.act(db, 'package', event)
                event = {'event_id': 'check', 'op': 'resolve', 'slot': 'program'}
                result = store.act(db, 'loader', event)
                self.assertEqual(result['decision'], expected)
                self.assertEqual(result, store.act(db, 'loader', event))
            finally:
                db.close()
            self.assertTrue(store.replay(path)['verified'])

    def test_naive_orders_each_break_an_abi(self):
        self.exercise('app_first', 'program_abi_missing')
        self.exercise('library_first', 'program_abi_missing')
        self.exercise('end', 'program_loadable')

    def test_transitive_bridge_loads(self):
        self.exercise('bridge', 'program_loadable')
