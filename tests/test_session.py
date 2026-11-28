import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from preemptcourt import loader, store

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / 'fixtures'


def _load(name):
    return json.loads((FIX / name).read_text(encoding='utf-8'))


class SessionCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'session.sqlite'
        self.db = store.connect(str(self.path))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def feed(self, name, subsystem='package'):
        return [store.act(self.db, subsystem, event) for event in _load(name)]

    def session(self, name):
        return self.feed(name, 'session')

    def package_start(self):
        self.feed('packages_start.json')

    def replay_ok(self):
        self.assertTrue(store.replay(str(self.path))['verified'])


class LoaderContractTests(SessionCase):
    def test_published_but_uninstalled_artifact_is_not_a_provider(self):
        self.package_start()
        # bridge is published in the catalog but occupies no slot yet.
        result = store.act(self.db, 'loader', {'event_id': 'r1', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(result['decision'], 'program_loadable')
        chain = {(b['consumer'], b['abi']): b['provider'] for b in result['bindings']}
        self.assertEqual(chain[('program', 'abi1')], 'runtime')
        self.assertNotIn('extra', {b['provider'] for b in result['bindings']})

    def test_naive_orders_break_abi_and_direct_swap_is_ambiguous(self):
        self.package_start()
        store.act(self.db, 'package', _load('packages_app_first.json')[0])
        missing = store.act(self.db, 'loader', {'event_id': 'm1', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(missing['decision'], 'program_abi_missing')
        self.assertEqual(missing['abi'], 'abi2')

    def test_bridge_chain_loads_through_installed_extra_slot(self):
        self.package_start()
        for event in _load('packages_bridge.json'):
            store.act(self.db, 'package', event)
        result = store.act(self.db, 'loader', {'event_id': 'b1', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(result['decision'], 'program_loadable')
        chain = {(b['consumer'], b['abi']): b['provider'] for b in result['bindings']}
        self.assertEqual(chain[('program', 'abi2')], 'extra')
        self.assertEqual(chain[('extra', 'abi1')], 'runtime')

    def test_double_abi2_provider_is_ambiguous_until_binding_pins_one(self):
        self.package_start()
        for event in _load('packages_bridge.json'):
            store.act(self.db, 'package', event)
        store.act(self.db, 'package',
                  {'event_id': 'lib2-swap', 'op': 'install', 'slot': 'runtime', 'artifact': 'lib2'})
        ambiguous = store.act(self.db, 'loader', {'event_id': 'a1', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(ambiguous['decision'], 'program_abi_ambiguous')
        self.assertEqual(ambiguous['abi'], 'abi2')
        self.assertEqual(ambiguous['providers'], ['extra', 'runtime'])
        # An explicit binding inside the same physical step is the only cure.
        loader.set_binding(self.db, 'abi2', 'runtime', 'pin-1')
        pinned = store.act(self.db, 'loader', {'event_id': 'a2', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(pinned['decision'], 'program_loadable')
        self.assertEqual(pinned['bindings'][0]['provider'], 'runtime')
        # Removing the bridge first leaves f2 without any unique abi2 path.
        store.act(self.db, 'package', {'event_id': 'rm-extra', 'op': 'remove', 'slot': 'extra'})
        still = store.act(self.db, 'loader', {'event_id': 'a3', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(still['decision'], 'program_loadable')
        store.act(self.db, 'package',
                  {'event_id': 'lib1-back', 'op': 'install', 'slot': 'runtime', 'artifact': 'lib1'})
        loader.drop_binding(self.db, 'abi2')
        broken = store.act(self.db, 'loader', {'event_id': 'a4', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(broken['decision'], 'program_abi_missing')

    def test_binding_goes_stale_when_its_provider_slot_changes(self):
        self.package_start()
        for event in _load('packages_bridge.json'):
            store.act(self.db, 'package', event)
        loader.set_binding(self.db, 'abi2', 'extra', 'pin-bridge')
        store.act(self.db, 'package',
                  {'event_id': 'bridge-out', 'op': 'install', 'slot': 'extra', 'artifact': 'bridge2'})
        stale = store.act(self.db, 'loader', {'event_id': 's1', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(stale['decision'], 'program_binding_stale')
        self.assertEqual(stale['abi'], 'abi2')

    def test_dependency_cycle_is_refused(self):
        self.feed('packages_start.json')
        store.act(self.db, 'package',
                  {'event_id': 'pub-cyc-a', 'op': 'publish', 'artifact': 'cyc-a',
                   'provides': ['ca'], 'requires': ['cb']})
        store.act(self.db, 'package',
                  {'event_id': 'pub-cyc-b', 'op': 'publish', 'artifact': 'cyc-b',
                   'provides': ['cb'], 'requires': ['ca']})
        store.act(self.db, 'package',
                  {'event_id': 'pub-cyc-app', 'op': 'publish', 'artifact': 'cyc-app',
                   'provides': [], 'requires': ['ca']})
        store.act(self.db, 'package',
                  {'event_id': 'cyc-program', 'op': 'install', 'slot': 'program', 'artifact': 'cyc-app'})
        store.act(self.db, 'package',
                  {'event_id': 'cyc-x', 'op': 'install', 'slot': 'extra', 'artifact': 'cyc-a'})
        store.act(self.db, 'package',
                  {'event_id': 'cyc-y', 'op': 'install', 'slot': 'runtime', 'artifact': 'cyc-b'})
        result = store.act(self.db, 'loader', {'event_id': 'cyc-r', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(result['decision'], 'program_abi_cycle')

    def test_resolution_always_reads_current_occupancy(self):
        self.package_start()
        first = store.act(self.db, 'loader', {'event_id': 'fresh-1', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(first['artifact'], 'f1')
        store.act(self.db, 'package', _load('packages_app_first.json')[0])
        second = store.act(self.db, 'loader', {'event_id': 'fresh-2', 'op': 'resolve', 'slot': 'program'})
        self.assertEqual(second['decision'], 'program_abi_missing')


class ContinuousSessionTests(SessionCase):
    def test_normal_handoff_keeps_launch_path_and_returns_extra(self):
        self.package_start()
        results = self.session('session_normal.json')
        decisions = [r['decision'] for r in results]
        self.assertEqual(decisions[0], 'session_opened')
        self.assertTrue({'step_accepted'}.issubset(set(decisions)))
        self.assertEqual(decisions[-1], 'session_confirmed')
        launches = [r for r in results if r['decision'] == 'launch_authorized']
        # f1 launch, f2-via-bridge launch and final f2+lib2 launch all got receipts.
        self.assertEqual(len(launches), 3)
        for receipt in launches:
            self.assertTrue(receipt['chain'])
            self.assertTrue(receipt['receipt'].startswith('receipt:'))
        slots = store.many(self.db, 'SELECT slot,artifact FROM package_slots ORDER BY slot')
        self.assertEqual({row['slot']: row['artifact'] for row in slots},
                         {'program': 'f2', 'runtime': 'lib2'})
        self.replay_ok()

    def test_each_step_moves_only_one_slot(self):
        self.package_start()
        self.session('session_normal.json')
        steps = store.many(self.db, 'SELECT occupancy FROM upgrade_steps ORDER BY id')
        previous = {'program': 'f1', 'runtime': 'lib1'}
        for row in steps:
            current = json.loads(row['occupancy'])
            changed = [slot for slot in set(previous) | set(current)
                       if previous.get(slot) != current.get(slot)]
            self.assertEqual(len(changed), 1, (previous, current))
            previous = current

    def test_rollback_after_lib2_installed_returns_to_f1_lib1_and_releases_extra(self):
        self.package_start()
        results = self.session('session_rollback.json')
        decisions = [r['decision'] for r in results]
        self.assertEqual(decisions[-1], 'rollback_complete')
        # Every launch requested before or during rollback kept a real receipt.
        self.assertNotIn('launch_program_abi_missing', decisions)
        self.assertEqual(sum(d == 'launch_authorized' for d in decisions), 3)
        session = store.one(self.db, "SELECT * FROM upgrade_sessions WHERE id='upgrade-rb'")
        self.assertEqual(session['status'], 'rolled_back')
        slots = {row['slot']: row['artifact']
                 for row in store.many(self.db, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f1', 'runtime': 'lib1'})
        self.assertEqual(loader.current_bindings(self.db), {})
        self.replay_ok()

    def test_rollback_never_revokes_an_authorized_launch(self):
        self.package_start()
        self.session('session_rollback.json')
        rows = store.many(self.db, "SELECT id,status,receipt FROM launch_requests ORDER BY id")
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row['status'], 'authorized')
            self.assertIsNotNone(row['receipt'])

    def test_duplicate_launch_id_and_step_event_id_cannot_replay(self):
        self.package_start()
        store.act(self.db, 'session',
                  {'event_id': 'dup-open', 'op': 'open', 'id': 'dup', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        first = store.act(self.db, 'session',
                          {'event_id': 'dup-req', 'op': 'launch', 'session': 'dup',
                           'request_id': 'req-x', 'slot': 'program'})
        self.assertEqual(first['decision'], 'launch_authorized')
        again = store.act(self.db, 'session',
                          {'event_id': 'dup-req-2', 'op': 'launch', 'session': 'dup',
                           'request_id': 'req-x', 'slot': 'program'})
        self.assertEqual(again['decision'], 'launch_duplicate')
        move = {'event_id': 'dup-move', 'op': 'step', 'session': 'dup', 'slot': 'extra',
                'artifact': 'bridge'}
        self.assertEqual(store.act(self.db, 'session', move)['decision'], 'step_accepted')
        self.assertEqual(store.act(self.db, 'session', move)['decision'], 'step_accepted')
        self.assertEqual(store.many(self.db,
                                    "SELECT COUNT(*) n FROM upgrade_steps WHERE event_id='dup-move'")[0]['n'], 1)

    def test_confirm_requires_target_slots_and_returned_extra(self):
        self.package_start()
        store.act(self.db, 'session',
                  {'event_id': 'c-open', 'op': 'open', 'id': 'c', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        early = store.act(self.db, 'session',
                          {'event_id': 'c-early', 'op': 'confirm', 'session': 'c'})
        self.assertEqual(early['decision'], 'confirm_target_not_occupied')
        store.act(self.db, 'session',
                  {'event_id': 'c-bridge', 'op': 'step', 'session': 'c', 'slot': 'extra',
                   'artifact': 'bridge'})
        store.act(self.db, 'session',
                  {'event_id': 'c-f2', 'op': 'step', 'session': 'c', 'slot': 'program',
                   'artifact': 'f2'})
        store.act(self.db, 'session',
                  {'event_id': 'c-lib2', 'op': 'step', 'session': 'c', 'slot': 'runtime',
                   'artifact': 'lib2', 'set_binds': {'abi2': 'runtime'}})
        borrowed = store.act(self.db, 'session',
                             {'event_id': 'c-borrowed', 'op': 'confirm', 'session': 'c'})
        self.assertEqual(borrowed['decision'], 'confirm_extra_not_returned')


    def test_fallback_route_exists_after_every_committed_step(self):
        self.package_start()
        self.feed('session_normal.json', 'session')
        session_id = 'upgrade-normal'
        rows = store.many(self.db,
                          'SELECT id,occupancy FROM upgrade_steps WHERE session_id=? ORDER BY id',
                          (session_id,))
        session = store.one(self.db, "SELECT * FROM upgrade_sessions WHERE id='upgrade-normal'")
        start = json.loads(session['initial_occupancy'])
        from preemptcourt import session as session_mod
        cat = session_mod._catalog(self.db)
        for row in rows:
            state = json.loads(row['occupancy'])
            route = session_mod._plan(cat, state, start, session_mod.ROLE_SLOTS, True)
            self.assertIsNotNone(route, state)

    def test_no_authorized_launch_is_revoked_to_reclaim_extra(self):
        self.package_start()
        self.session('session_rollback.json')
        # The extra slot is released by a slot removal, never by denying a
        # previously authorized launch; every request keeps its receipt.
        rows = store.many(self.db, 'SELECT status,receipt FROM launch_requests')
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row['status'], 'authorized')
            self.assertTrue(row['receipt'])
        self.assertEqual(0, store.many(self.db,
                                       "SELECT COUNT(*) n FROM package_slots WHERE slot='extra'")[0]['n'])


class RecoveryTests(SessionCase):
    def test_takeover_continues_from_last_committed_slots_and_authorizations(self):
        self.package_start()
        self.session('session_rollback.json')
        receipts_before = store.many(self.db, 'SELECT * FROM launch_requests ORDER BY id')
        steps_before = store.many(self.db, 'SELECT COUNT(*) n FROM upgrade_steps')[0]['n']
        self.db.close()
        # A takeover process opens the same durable event store.
        resumed = store.connect(str(self.path))
        self.assertTrue(store.replay(str(self.path))['verified'])
        session = store.one(resumed, "SELECT * FROM upgrade_sessions WHERE id='upgrade-rb'")
        self.assertEqual(session['status'], 'rolled_back')
        slots = {row['slot']: row['artifact']
                 for row in store.many(resumed, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f1', 'runtime': 'lib1'})
        # Replaying the same operation number returns the stored receipt and
        # cannot occupy another slot or redo the step.
        last = store.many(resumed, 'SELECT event_id FROM upgrade_steps ORDER BY id DESC LIMIT 1')[0]
        repeated = store.act(resumed, 'session',
                             {'event_id': last['event_id'], 'op': 'step',
                              'session': 'upgrade-rb', 'slot': 'extra', 'remove': True})
        self.assertEqual(repeated['decision'], 'rollback_complete')
        self.assertEqual(store.many(resumed, 'SELECT COUNT(*) n FROM upgrade_steps')[0]['n'],
                         steps_before)
        # Existing launch receipts are preserved, not re-issued or revoked.
        receipts_after = store.many(resumed, 'SELECT * FROM launch_requests ORDER BY id')
        self.assertEqual([dict(r) for r in receipts_after],
                         [dict(r) for r in receipts_before])
        resumed.close()

    def test_uncommitted_extra_direction_leaves_committed_state_intact(self):
        self.package_start()
        store.act(self.db, 'session',
                  {'event_id': 'rec-open', 'op': 'open', 'id': 'rec', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        denied = store.act(self.db, 'session',
                           {'event_id': 'rec-bad', 'op': 'step', 'session': 'rec',
                            'slot': 'program', 'artifact': 'f2'})
        self.assertEqual(denied['decision'], 'step_breaks_launch')
        self.db.close()
        resumed = store.connect(str(self.path))
        self.assertEqual(store.many(resumed, 'SELECT COUNT(*) n FROM upgrade_steps')[0]['n'], 0)
        slots = {row['slot']: row['artifact']
                 for row in store.many(resumed, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f1', 'runtime': 'lib1'})
        # The committed session can still be driven forward along the safe route.
        store.act(resumed, 'session',
                  {'event_id': 'rec-bridge', 'op': 'step', 'session': 'rec',
                   'slot': 'extra', 'artifact': 'bridge'})
        self.assertTrue(store.replay(str(self.path))['verified'])
        resumed.close()


class SessionGateTests(SessionCase):
    def test_step_that_breaks_launch_is_refused(self):
        self.package_start()
        store.act(self.db, 'session',
                  {'event_id': 'brk-open', 'op': 'open', 'id': 'brk', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        bad = store.act(self.db, 'session',
                        {'event_id': 'brk-f2', 'op': 'step', 'session': 'brk',
                         'slot': 'program', 'artifact': 'f2'})
        self.assertEqual(bad['decision'], 'step_breaks_launch')
        slots = {row['slot']: row['artifact']
                 for row in store.many(self.db, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f1', 'runtime': 'lib1'})

    def test_ambiguity_cannot_be_accepted_without_a_binding_change(self):
        self.package_start()
        store.act(self.db, 'session',
                  {'event_id': 'amb-open', 'op': 'open', 'id': 'amb', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        store.act(self.db, 'session',
                  {'event_id': 'amb-bridge', 'op': 'step', 'session': 'amb', 'slot': 'extra',
                   'artifact': 'bridge'})
        store.act(self.db, 'session',
                  {'event_id': 'amb-f2', 'op': 'step', 'session': 'amb', 'slot': 'program',
                   'artifact': 'f2'})
        bare = store.act(self.db, 'session',
                         {'event_id': 'amb-bare', 'op': 'step', 'session': 'amb',
                          'slot': 'runtime', 'artifact': 'lib2'})
        # Two abi2 providers cannot be treated as a temporary success.
        self.assertEqual(bare['decision'], 'step_breaks_launch')
        pinned = store.act(self.db, 'session',
                           {'event_id': 'amb-pin', 'op': 'step', 'session': 'amb',
                            'slot': 'runtime', 'artifact': 'lib2',
                            'set_binds': {'abi2': 'runtime'}})
        self.assertEqual(pinned['decision'], 'step_accepted')
        result = store.act(self.db, 'loader', {'event_id': 'amb-resolve', 'op': 'resolve',
                                               'slot': 'program'})
        self.assertEqual(result['decision'], 'program_loadable')

    def test_binding_must_ride_with_the_slot_update(self):
        self.package_start()
        store.act(self.db, 'session',
                  {'event_id': 'pin-open', 'op': 'open', 'id': 'pin', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        bogus = store.act(self.db, 'session',
                          {'event_id': 'pin-bogus', 'op': 'step', 'session': 'pin',
                           'slot': 'extra', 'artifact': 'bridge',
                           'set_binds': {'abi2': 'runtime'}})
        self.assertEqual(bogus['decision'], 'step_binding_unavailable')


class CatalogReductionTests(SessionCase):
    def test_bridge2_only_catalog_searches_out_another_binding_driven_route(self):
        # With bridge removed from the catalog the planner must find a
        # different handoff.  It exists only because the administrator pins
        # the crossed abi1 provision to the library, then to bridge2, each
        # binding change riding inside the slot step that needs it.
        self.feed('catalog_bridge2_only.json')
        results = self.session('session_bridge2_only.json')
        self.assertEqual(results[0]['decision'], 'session_opened')
        self.assertEqual(results[-1]['decision'], 'session_confirmed')
        # f1 served while it held the program slot, then f2 after taking over.
        authorized = [r for r in results if r['decision'] == 'launch_authorized']
        self.assertEqual(len(authorized), 2)
        first_chain = {(b['consumer'], b['abi']): b['provider'] for b in authorized[0]['chain']}
        second_chain = {(b['consumer'], b['abi']): b['provider'] for b in authorized[1]['chain']}
        self.assertEqual(first_chain[('program', 'abi1')], 'runtime')
        self.assertEqual(second_chain[('program', 'abi2')], 'runtime')
        slots = {row['slot']: row['artifact']
                 for row in store.many(self.db, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f2', 'runtime': 'lib2'})
        bindings = loader.current_bindings(self.db)
        self.assertEqual(bindings, {'abi2': 'runtime'})
        self.replay_ok()

    def test_bridge2_route_rejects_binding_that_points_at_a_broken_bridge(self):
        self.feed('catalog_bridge2_only.json')
        store.act(self.db, 'session',
                  {'event_id': 'b2-open', 'op': 'open', 'id': 'b2', 'contract': 'continuous',
                   'target_program': 'f2', 'target_runtime': 'lib2'})
        # Before lib2 exists, bridge2's own new-base dependency is open, so
        # pinning abi1 to it cannot produce a complete chain.
        bad = store.act(self.db, 'session',
                        {'event_id': 'b2-bad-pin', 'op': 'step', 'session': 'b2',
                         'slot': 'extra', 'artifact': 'bridge2',
                         'set_binds': {'abi1': 'extra'}})
        self.assertEqual(bad['decision'], 'step_breaks_launch')
        good = store.act(self.db, 'session',
                         {'event_id': 'b2-good-pin', 'op': 'step', 'session': 'b2',
                          'slot': 'extra', 'artifact': 'bridge2',
                          'set_binds': {'abi1': 'runtime'}})
        self.assertEqual(good['decision'], 'step_accepted')

    def test_full_catalog_uses_bridge_route_when_bridge2_is_irrelevant(self):
        # Same initial and target as the reduced catalogs: the full catalog
        # still finds the executable bridge handoff (the required alternative
        # search over a different catalog).
        self.package_start()
        results = self.session('session_normal.json')
        self.assertEqual(results[0]['decision'], 'session_opened')
        self.assertEqual(results[-1]['decision'], 'session_confirmed')

    def test_catalog_without_any_bridge_rejects_the_first_step(self):
        self.feed('catalog_no_bridge.json')
        opened = store.act(self.db, 'session',
                           {'event_id': 'z-open', 'op': 'open', 'id': 'z',
                            'contract': 'continuous', 'target_program': 'f2',
                            'target_runtime': 'lib2'})
        self.assertEqual(opened['decision'], 'session_infeasible')
        # No session exists, so even a manual first move cannot be booked under it.
        move = store.act(self.db, 'session',
                         {'event_id': 'z-move', 'op': 'step', 'session': 'z',
                          'slot': 'program', 'artifact': 'f2'})
        self.assertEqual(move['decision'], 'session_unknown')
        slots = {row['slot']: row['artifact']
                 for row in store.many(self.db, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f1', 'runtime': 'lib1'})

    def test_downtime_contract_still_feasible_without_bridges(self):
        self.feed('catalog_no_bridge.json')
        opened = store.act(self.db, 'session',
                           {'event_id': 'd-open', 'op': 'open', 'id': 'd',
                            'contract': 'downtime', 'target_program': 'f2',
                            'target_runtime': 'lib2'})
        self.assertEqual(opened['decision'], 'session_opened')
        self.assertEqual(opened['steps_planned'], 2)


class DowntimeContractTests(SessionCase):
    def test_requests_remain_pending_until_both_slots_land(self):
        self.package_start()
        results = self.session('session_downtime.json')
        decisions = [r['decision'] for r in results]
        self.assertEqual(decisions.count('launch_pending'), 2)
        # The request arriving once both slots land is adjudicated immediately.
        self.assertEqual(decisions.count('launch_authorized'), 1)
        final_step = next(r for r in results if r.get('launches'))
        self.assertEqual([item['decision'] for item in final_step['launches']],
                         ['launch_authorized', 'launch_authorized'])
        for item in final_step['launches']:
            self.assertTrue(item['chain'])
        self.assertEqual(decisions[-1], 'session_confirmed')
        rows = store.many(self.db, 'SELECT status FROM launch_requests')
        self.assertTrue(rows)
        self.assertTrue(all(row['status'] == 'authorized' for row in rows))
        self.replay_ok()

    def test_downtime_rollback_keeps_pending_requests_and_returns_both_slots(self):
        self.package_start()
        for event in _load('session_downtime.json')[:-3]:
            store.act(self.db, 'session', event)
        armed = store.act(self.db, 'session',
                          {'event_id': 'down-rb', 'op': 'rollback', 'session': 'upgrade-down'})
        self.assertEqual(armed['decision'], 'rollback_armed')
        for index, move in enumerate(armed['route']):
            step = {'event_id': f'down-rb-step-{index}', 'op': 'step',
                    'session': 'upgrade-down', 'slot': move['slot']}
            if move['artifact'] is None:
                step['remove'] = True
            else:
                step['artifact'] = move['artifact']
            result = store.act(self.db, 'session', step)
            self.assertIn(result['decision'], ('step_accepted', 'rollback_complete'))
        slots = {row['slot']: row['artifact']
                 for row in store.many(self.db, 'SELECT slot,artifact FROM package_slots')}
        self.assertEqual(slots, {'program': 'f1', 'runtime': 'lib1'})
        pending = store.many(self.db, "SELECT id,status FROM launch_requests ORDER BY id")
        self.assertTrue(pending)
        self.assertTrue(all(row['status'] == 'pending' for row in pending))
        self.replay_ok()

    def test_continuous_and_downtime_differ_on_the_same_request_stream(self):
        # Same initial state, catalog, target and one request per step: the
        # continuous contract receipts mid-upgrade; downtime holds them pending.
        self.package_start()
        continuous = []
        continuous.append(store.act(self.db, 'session',
                                    {'event_id': 'cmp-open', 'op': 'open', 'id': 'cmp',
                                     'contract': 'continuous', 'target_program': 'f2',
                                     'target_runtime': 'lib2'}))
        continuous.append(store.act(self.db, 'session',
                                    {'event_id': 'cmp-req', 'op': 'launch', 'session': 'cmp',
                                     'request_id': 'cmp-req-1', 'slot': 'program'}))
        self.assertEqual(continuous[-1]['decision'], 'launch_authorized')

        with TemporaryDirectory() as other:
            path = Path(other) / 'down.sqlite'
            db2 = store.connect(str(path))
            for event in _load('packages_start.json'):
                store.act(db2, 'package', event)
            store.act(db2, 'session',
                      {'event_id': 'cmp2-open', 'op': 'open', 'id': 'cmp2',
                       'contract': 'downtime', 'target_program': 'f2', 'target_runtime': 'lib2'})
            pending = store.act(db2, 'session',
                                {'event_id': 'cmp2-req', 'op': 'launch', 'session': 'cmp2',
                                 'request_id': 'cmp2-req-1', 'slot': 'program'})
            self.assertEqual(pending['decision'], 'launch_pending')
            db2.close()
            self.assertTrue(store.replay(str(path))['verified'])


if __name__ == '__main__':
    unittest.main()
