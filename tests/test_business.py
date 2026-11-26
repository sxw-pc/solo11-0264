import json
import tempfile
import unittest
from pathlib import Path
import preemptcourt
from preemptcourt.store import connect,act,replay,one

ROOT=Path(__file__).resolve().parents[1]

class Business(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'state.sqlite';self.db=connect(str(self.path))
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def fixture(self,name):
        module=name.split('_')[0]
        return [act(self.db,module,x) for x in json.loads((ROOT/'fixtures'/f'{name}.json').read_text(encoding='utf-8'))]
    def base(self):
        for name in ('guard_normal','plan_normal','loss_normal'):self.fixture(name)

    def test_minimum_protection_and_two_role_exemption(self):
        self.fixture('guard_normal')
        self.assertEqual(act(self.db,'guard',{'event_id':'guard-pod-b','op':'evaluate','workload':'pod-b','at':20})['decision'],'protected_minimum')
        self.assertEqual(act(self.db,'guard',{'event_id':'guard-pod-a','op':'evaluate','workload':'pod-a','at':20})['decision'],'interruptible')
        self.assertEqual(self.fixture('guard_failure')[1]['decision'],'exemption_denied')

    def test_replacement_readiness_and_guard_revision_gate_execution(self):
        self.fixture('guard_normal')
        steps=json.loads((ROOT/'fixtures/plan_normal.json').read_text(encoding='utf-8'))
        for step in steps[:2]:act(self.db,'plan',step)
        self.assertEqual(act(self.db,'plan',dict(steps[3],event_id='exec-unready'))['decision'],'execution_denied')
        act(self.db,'plan',steps[2])
        self.assertEqual(act(self.db,'guard',{'event_id':'guard-v2','op':'contract','id':'svc-a','tenant':'tenant-a','service':'checkout','revision':2,'min_alive':2})['decision'],'guard_active')
        self.assertEqual(act(self.db,'plan',steps[3])['decision'],'execution_denied')

    def test_expired_exemption_cannot_authorize_preemption(self):
        self.fixture('guard_normal')
        steps=json.loads((ROOT/'fixtures/plan_normal.json').read_text(encoding='utf-8'))
        act(self.db,'plan',dict(steps[0],deadline=70))
        for step in steps[1:3]:act(self.db,'plan',step)
        self.assertEqual(act(self.db,'plan',dict(steps[3],event_id='late-exec',at=51))['decision'],'protected_minimum')
        self.assertEqual(one(self.db,"SELECT alive FROM workloads WHERE id='pod-a'")['alive'],1)

    def test_exemption_changes_persisted_loss_liability(self):
        self.base()
        self.assertEqual(one(self.db,"SELECT liable FROM loss_windows WHERE id='loss-a'")['liable'],'authorized')
        self.assertEqual(act(self.db,'loss',{'event_id':'assess-liable','op':'assess','window':'loss-a','rate':2,'cap':100})['liable'],'authorized')

    def test_preemption_loss_uses_execution_and_restore_receipts(self):
        self.base()
        self.assertEqual(one(self.db,"SELECT alive FROM workloads WHERE id='pod-a'")['alive'],1)
        self.assertEqual(one(self.db,"SELECT status FROM credit_receipts WHERE id='credit-a'")['status'],'paid')
        self.assertEqual(self.fixture('plan_failure')[-1]['decision'],'protected_minimum')
        self.assertEqual(self.fixture('loss_failure')[0]['decision'],'already_paid')

    def test_failed_case_cannot_fabricate_compensable_loss(self):
        self.base();self.fixture('plan_failure')
        results=[act(self.db,'loss',x) for x in json.loads((ROOT/'fixtures/path.json').read_text(encoding='utf-8'))]
        self.assertEqual(results[0]['decision'],'unexecuted_case')
        self.assertEqual(results[1]['decision'],'assessment_denied')

    def test_all_fixtures_replay_and_module_origin(self):
        self.base()
        for name in ('guard_failure','plan_failure','loss_failure'):self.fixture(name)
        for x in json.loads((ROOT/'fixtures/path.json').read_text(encoding='utf-8')):act(self.db,'loss',x)
        self.assertEqual(Path(preemptcourt.__file__).resolve().parents[1],ROOT)
        result=replay(str(self.path));self.assertTrue(result['verified'],result)
        self.assertEqual(result['decisions'],25)

print('module_file',preemptcourt.__file__)
