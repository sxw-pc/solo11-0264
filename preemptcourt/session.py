"""Executable upgrade sessions that keep an installed program launchable.

Two contracts are supported:

* ``continuous`` — the running program must remain resolvable through a
  complete dependency chain after every slot step.  A temporary ``extra`` slot
  may be borrowed and must be returned by the time the upgrade is confirmed.
* ``downtime`` — only the ``program`` and ``runtime`` slots exist; new launch
  requests are held pending until both target artifacts occupy their slots,
  then they are all adjudicated against the real occupancy.

Every step swaps at most one physical slot.  Version choice, explicit loader
bindings and the launch gate decision are journaled together with that one
step.  A planner searches a safe route (each intermediate state loadable and
still able to reach the target, hence always keeping a fallback route back to
the initial state) before the first step is accepted.
"""
import json

from . import loader
from .store import many, one

SCHEMA = """
CREATE TABLE IF NOT EXISTS upgrade_sessions(id TEXT PRIMARY KEY, contract TEXT NOT NULL, target_program TEXT NOT NULL, target_runtime TEXT NOT NULL, extra_slot TEXT NOT NULL, status TEXT NOT NULL, route TEXT NOT NULL, initial_occupancy TEXT NOT NULL, opened_event TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS upgrade_steps(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, event_id TEXT UNIQUE, slot TEXT, artifact TEXT, drop_binds TEXT, set_binds TEXT, occupancy TEXT NOT NULL, decision TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS launch_requests(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, slot TEXT NOT NULL, status TEXT NOT NULL, receipt TEXT);
"""

ROLE_SLOTS = ('program', 'runtime', 'extra')


def _catalog(db):
    return {row['artifact']: {'provides': json.loads(row['provides']),
                              'requires': json.loads(row['requires'])}
            for row in many(db, 'SELECT artifact,provides,requires FROM package_artifacts ORDER BY artifact')}


def _occupancy(db):
    return {row['slot']: row['artifact']
            for row in many(db, 'SELECT slot,artifact FROM package_slots ORDER BY slot')}


def _rows(occ, catalog):
    return [{'slot': slot, 'artifact': artifact,
             'provides': json.dumps(catalog[artifact]['provides']),
             'requires': json.dumps(catalog[artifact]['requires'])}
            for slot, artifact in sorted(occ.items()) if artifact is not None]


def _role_of(meta):
    """Slot role implied by an artifact's ABI surface.

    Applications provide nothing and consume an ABI (program slot); base
    libraries provide ABIs without consuming any (runtime slot); bridges both
    provide and consume (the borrowable extra slot).
    """
    if not meta['provides'] and meta['requires']:
        return 'program'
    if meta['provides'] and not meta['requires']:
        return 'runtime'
    if meta['provides'] and meta['requires']:
        return 'extra'
    return None


def _allowed_artifacts(slot, catalog):
    return sorted(artifact for artifact, meta in catalog.items() if _role_of(meta) == slot)


def _strictly_loadable(occ, catalog, slot, bindings=None):
    """Unique, acyclic, fully-backed resolution under the given bindings."""
    return loader.resolve_rows(_rows(occ, catalog), slot, bindings or {})['decision'] == 'program_loadable'


def _bindable_loadable(occ, catalog, slot):
    """Whether the occupancy admits some complete acyclic chain.

    A missing provider or a dependency cycle can never be repaired by an
    administrator, so the state is unusable.  Ambiguity is repairable because
    each ambiguous ABI may be pinned to one of its installed provider slots
    inside the very slot step that creates the ambiguity.  Bindings are not
    fixed here because they are themselves changed by later slot steps; the
    strict unique-resolution gate is enforced separately on every step.
    """
    rows = _rows(occ, catalog)
    providers, by_slot = loader._maps(rows)
    if slot not in by_slot:
        return False

    def works(name, on_stack):
        if name in on_stack:
            return False
        stack = on_stack | {name}
        for abi in json.loads(by_slot[name]['requires']):
            choices = providers.get(abi, [])
            if not choices or not any(works(provider, stack) for provider in choices):
                return False
        return True

    return works(slot, frozenset())


def _plan(catalog, start, goal, slots, require_loadable):
    """Breadth-first search for a one-swap-per-step handoff route."""
    goal = {slot: artifact for slot, artifact in goal.items() if artifact is not None}
    start_key = tuple(sorted(start.items()))
    goal_key = tuple(sorted(goal.items()))
    queue = [start_key]
    parents = {start_key: None}
    while queue:
        state_key = queue.pop(0)
        if state_key == goal_key:
            path = []
            cur = state_key
            while parents[cur] is not None:
                prev, move = parents[cur]
                path.append(move)
                cur = prev
            path.reverse()
            return path
        state = dict(state_key)
        for slot in slots:
            current = state.get(slot)
            options = list(_allowed_artifacts(slot, catalog))
            if slot == 'extra':
                options.append(None)
            for artifact in options:
                nxt = dict(state)
                if artifact is None:
                    nxt.pop(slot, None)
                else:
                    nxt[slot] = artifact
                nxt_key = tuple(sorted(nxt.items()))
                if nxt_key in parents:
                    continue
                if require_loadable and 'program' in nxt and not _bindable_loadable(nxt, catalog, 'program'):
                    continue
                parents[nxt_key] = (state_key, {'slot': slot, 'artifact': artifact})
                queue.append(nxt_key)
    return None


def _reachability(catalog, state, goal, slots, require_loadable):
    return _plan(catalog, state, goal, slots, require_loadable) is not None


def _denied(reason, **extra):
    return {'decision': reason, **extra}


def open_session(db, command):
    sid = command.get('id')
    contract = command.get('contract')
    target_program = command.get('target_program')
    target_runtime = command.get('target_runtime')
    if not sid or contract not in ('continuous', 'downtime') or not target_program or not target_runtime:
        return _denied('session_denied')
    if one(db, 'SELECT 1 FROM upgrade_sessions WHERE id=?', (sid,)):
        return _denied('session_exists', session=sid)
    catalog = _catalog(db)
    if target_program not in catalog or target_runtime not in catalog:
        return _denied('session_target_unpublished',
                       target_program=target_program, target_runtime=target_runtime)
    if _role_of(catalog[target_program]) != 'program' or _role_of(catalog[target_runtime]) != 'runtime':
        return _denied('session_target_role',
                       target_program=target_program, target_runtime=target_runtime)
    occ = _occupancy(db)
    if occ.get('program') is None or occ.get('runtime') is None:
        return _denied('session_missing_base_slots')
    extra = None if contract == 'downtime' else 'extra'
    slots = ('program', 'runtime') if contract == 'downtime' else ROLE_SLOTS
    goal = {'program': target_program, 'runtime': target_runtime}
    if contract == 'continuous':
        if not _strictly_loadable(occ, catalog, 'program'):
            return _denied('session_start_unloadable')
        goal['extra'] = None
    route = _plan(catalog, occ, goal, slots, contract == 'continuous')
    if route is None:
        return _denied('session_infeasible', session=sid)
    db.execute('INSERT INTO upgrade_sessions VALUES(?,?,?,?,?,?,?,?,?)',
               (sid, contract, target_program, target_runtime, extra or '', 'active',
                json.dumps(route, ensure_ascii=False), json.dumps(occ, sort_keys=True),
                command['event_id']))
    return {'decision': 'session_opened', 'session': sid, 'contract': contract,
            'steps_planned': len(route), 'route': route}


def _adjudicate_launches(db, session, gate_open):
    requests = many(db, 'SELECT * FROM launch_requests WHERE session_id=? AND status=? ORDER BY id',
                    (session['id'], 'pending'))
    outcomes = []
    if not requests or (session['contract'] == 'downtime' and not gate_open):
        return outcomes
    rows = loader.installed_rows(db)
    bindings = loader.current_bindings(db)
    for request in requests:
        result = loader.resolve_rows(rows, request['slot'], bindings)
        if result['decision'] == 'program_loadable':
            receipt = f"receipt:{session['id']}:{request['id']}"
            db.execute('UPDATE launch_requests SET status=?,receipt=? WHERE id=?',
                       ('authorized', receipt, request['id']))
            outcomes.append({'request': request['id'], 'decision': 'launch_authorized',
                             'receipt': receipt, 'chain': result['bindings']})
        else:
            outcomes.append({'request': request['id'], 'decision': f"launch_{result['decision']}",
                             'reason': result})
    return outcomes


def step_session(db, command):
    sid = command.get('session')
    slot = command.get('slot')
    session = one(db, 'SELECT * FROM upgrade_sessions WHERE id=?', (sid,)) if sid else None
    if session is None:
        return _denied('session_unknown')
    if session['status'] not in ('active', 'rolling_back'):
        return _denied('session_not_active', status=session['status'])
    if not slot or (slot not in ROLE_SLOTS) or (slot == 'extra' and session['contract'] == 'downtime'):
        return _denied('step_denied_slot', slot=slot)
    removing = bool(command.get('remove'))
    artifact = command.get('artifact')
    if (removing and slot != 'extra') or (not removing and not artifact):
        return _denied('step_denied')
    catalog = _catalog(db)
    if not removing and artifact not in catalog:
        return _denied('package_missing', artifact=artifact)
    if not removing and _role_of(catalog[artifact]) != slot:
        return _denied('step_denied_role', slot=slot, artifact=artifact)
    set_binds = command.get('set_binds') or {}
    drop_binds = command.get('drop_binds') or []
    if not isinstance(set_binds, dict) or not isinstance(drop_binds, list):
        return _denied('step_denied_binding')
    current_bindings = loader.current_bindings(db)
    if any(abi not in current_bindings and command.get('require_existing') for abi in drop_binds):
        return _denied('step_binding_unknown')
    # Tentative new occupancy: exactly one physical slot changes in this step.
    occ = _occupancy(db)
    before = occ.get(slot)
    if not removing and before == artifact and not set_binds and not drop_binds:
        return _denied('step_no_change', slot=slot)
    tentative = dict(occ)
    if removing:
        tentative.pop(slot, None)
    else:
        tentative[slot] = artifact
    slots = ('program', 'runtime') if session['contract'] == 'downtime' else ROLE_SLOTS
    goal = {'program': session['target_program'], 'runtime': session['target_runtime']}
    if session['contract'] == 'continuous':
        goal['extra'] = None
    # Every binding kept, dropped or set must match the occupancy the step ends in.
    target_rows = {row['slot']: row for row in _rows(tentative, catalog)}
    provides_of = {name: set(json.loads(row['provides'])) for name, row in target_rows.items()}
    for abi, provider in set_binds.items():
        if provider not in provides_of or abi not in provides_of[provider]:
            return _denied('step_binding_unavailable', abi=abi, provider_slot=provider)
    for abi in current_bindings:
        if abi in drop_binds or abi in set_binds:
            continue
        provider = current_bindings[abi]
        if provider not in provides_of or abi not in provides_of[provider]:
            return _denied('step_binding_stale', abi=abi, provider_slot=provider)
    tentative_bindings = dict(current_bindings)
    for abi in drop_binds:
        tentative_bindings.pop(abi, None)
    tentative_bindings.update(set_binds)
    if session['contract'] == 'continuous':
        if tentative.get('program') is None:
            return _denied('step_breaks_launch', slot=slot)
        # Ambiguity is never a temporary success: the state the step ends in
        # must already resolve uniquely under the bindings carried by this step.
        verdict = loader.resolve_rows(_rows(tentative, catalog), 'program', tentative_bindings)
        if verdict['decision'] != 'program_loadable':
            return _denied('step_breaks_launch', slot=slot, detail=verdict)
    if not _reachability(catalog, tentative, goal, slots, session['contract'] == 'continuous'):
        return _denied('step_off_route', slot=slot)
    # Commit: one slot swap plus the binding changes that ride with it.
    if removing:
        db.execute('DELETE FROM package_slots WHERE slot=?', (slot,))
    else:
        db.execute('INSERT INTO package_slots VALUES(?,?) ON CONFLICT(slot) DO UPDATE SET artifact=excluded.artifact',
                   (slot, artifact))
    for abi in drop_binds:
        loader.drop_binding(db, abi)
    for abi, provider in sorted(set_binds.items()):
        loader.set_binding(db, abi, provider, command['event_id'])
    occ_after = _occupancy(db)
    gate_open = (occ_after.get('program') == session['target_program']
                 and occ_after.get('runtime') == session['target_runtime'])
    launches = _adjudicate_launches(db, session, gate_open)
    db.execute('INSERT INTO upgrade_steps(session_id,event_id,slot,artifact,drop_binds,set_binds,occupancy,decision) VALUES(?,?,?,?,?,?,?,?)',
               (sid, command['event_id'], slot, None if removing else artifact,
                json.dumps(drop_binds), json.dumps(set_binds, sort_keys=True),
                json.dumps(occ_after, sort_keys=True), 'step_accepted'))
    result = {'decision': 'step_accepted', 'session': sid,
              'slot': slot, 'artifact': None if removing else artifact,
              'occupancy': occ_after, 'launches': launches}
    if session['status'] == 'rolling_back':
        start = json.loads(session['initial_occupancy'])
        if occ_after == start:
            db.execute("UPDATE upgrade_sessions SET status='rolled_back' WHERE id=?", (sid,))
            result['decision'] = 'rollback_complete'
            result['status'] = 'rolled_back'
    return result


def launch(db, command):
    sid = command.get('session')
    request_id = command.get('request_id')
    slot = command.get('slot', 'program')
    session = one(db, 'SELECT * FROM upgrade_sessions WHERE id=?', (sid,)) if sid else None
    if session is None:
        return _denied('session_unknown')
    if session['status'] not in ('active', 'rolling_back'):
        return _denied('session_not_active', status=session['status'])
    if not request_id:
        return _denied('launch_denied')
    if one(db, 'SELECT 1 FROM launch_requests WHERE id=?', (request_id,)):
        return _denied('launch_duplicate', request_id=request_id)
    db.execute('INSERT INTO launch_requests VALUES(?,?,?,?,?)',
               (request_id, sid, slot, 'pending', None))
    occ = _occupancy(db)
    gate_open = (occ.get('program') == session['target_program']
                 and occ.get('runtime') == session['target_runtime'])
    outcomes = _adjudicate_launches(db, session, gate_open)
    outcome = next((item for item in outcomes if item['request'] == request_id), None)
    if outcome is None:
        return {'decision': 'launch_pending', 'session': sid, 'request_id': request_id,
                'slot': slot}
    return {'decision': outcome['decision'], 'session': sid, 'request_id': request_id,
            'slot': slot, **({'receipt': outcome['receipt'], 'chain': outcome['chain']}
                            if outcome['decision'] == 'launch_authorized' else {'reason': outcome['reason']})}


def confirm_session(db, command):
    sid = command.get('session')
    session = one(db, 'SELECT * FROM upgrade_sessions WHERE id=?', (sid,)) if sid else None
    if session is None:
        return _denied('session_unknown')
    if session['status'] != 'active':
        return _denied('session_not_active', status=session['status'])
    occ = _occupancy(db)
    if occ.get('program') != session['target_program'] or occ.get('runtime') != session['target_runtime']:
        return _denied('confirm_target_not_occupied')
    if session['contract'] == 'continuous' and occ.get('extra') is not None:
        return _denied('confirm_extra_not_returned', extra=occ['extra'])
    pending = many(db, "SELECT id FROM launch_requests WHERE session_id=? AND status='pending'", (sid,))
    if pending:
        return _denied('confirm_pending_launches', requests=[row['id'] for row in pending])
    result = loader.resolve_rows(loader.installed_rows(db), 'program', loader.current_bindings(db))
    if result['decision'] != 'program_loadable':
        return _denied('confirm_unloadable', detail=result)
    db.execute("UPDATE upgrade_sessions SET status='confirmed' WHERE id=?", (sid,))
    return {'decision': 'session_confirmed', 'session': sid, 'occupancy': occ,
            'chain': result['bindings']}


def rollback_session(db, command):
    sid = command.get('session')
    session = one(db, 'SELECT * FROM upgrade_sessions WHERE id=?', (sid,)) if sid else None
    if session is None:
        return _denied('session_unknown')
    if session['status'] not in ('active', 'rolling_back'):
        return _denied('rollback_unavailable', status=session['status'])
    start = json.loads(session['initial_occupancy'])
    catalog = _catalog(db)
    occ = _occupancy(db)
    slots = ('program', 'runtime') if session['contract'] == 'downtime' else ROLE_SLOTS
    route = _plan(catalog, occ, start, slots, session['contract'] == 'continuous')
    if route is None:
        return _denied('rollback_route_missing')
    db.execute("UPDATE upgrade_sessions SET status='rolling_back' WHERE id=?", (sid,))
    if occ == start:
        db.execute("UPDATE upgrade_sessions SET status='rolled_back' WHERE id=?", (sid,))
        return {'decision': 'rollback_complete', 'session': sid, 'status': 'rolled_back', 'route': []}
    return {'decision': 'rollback_armed', 'session': sid, 'route': route}


def handle(db, command):
    op = command.get('op')
    if op == 'open':
        return open_session(db, command)
    if op == 'step':
        return step_session(db, command)
    if op == 'launch':
        return launch(db, command)
    if op == 'confirm':
        return confirm_session(db, command)
    if op == 'rollback':
        return rollback_session(db, command)
    return {'decision': 'unknown_operation'}
