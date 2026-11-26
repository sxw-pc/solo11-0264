import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from preemptcourt.store import act, connect, replay


class OperationalEvidenceTest(unittest.TestCase):
    def fixture(self, database, module):
        path = Path(__file__).resolve().parents[1] / 'fixtures' / f'{module}_normal.json'
        commands = json.loads(path.read_text(encoding='utf-8'))
        return [act(database, module, command)['decision'] for command in commands]

    def test_archive_and_notice_operational_paths(self):
        with TemporaryDirectory() as folder:
            path = str(Path(folder) / 'ops.sqlite')
            database = connect(path)
            try:
                self.fixture(database, 'guard')
                self.fixture(database, 'plan')
                self.assertEqual(act(database, 'archive', {
                    'op':'retain', 'event_id':'no-archive', 'id':'archive-a', 'case':'case-a',
                    'at':31, 'retain_until':50, 'owner':'records',
                })['decision'], 'case_still_under_restoration')
                self.assertEqual(self.fixture(database, 'notice'), [
                    'contact_recorded', 'notice_sent', 'notice_ack_denied', 'notice_acknowledged',
                ])
                self.fixture(database, 'loss')
                self.assertEqual(self.fixture(database, 'archive'), [
                    'archive_retained', 'archive_retained', 'archive_expiry_denied',
                    'archive_expired', 'archive_unavailable',
                ])
            finally:
                database.close()
            self.assertTrue(replay(path)['verified'])
