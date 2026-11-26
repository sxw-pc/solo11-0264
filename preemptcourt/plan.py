from .store import one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS preemption_cases(id TEXT PRIMARY KEY,workload_id TEXT,guard_id TEXT,guard_revision INTEGER,priority INTEGER,deadline INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS replacement_seats(id TEXT PRIMARY KEY,case_id TEXT,node TEXT,domain TEXT,capacity INTEGER,generation INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS execution_receipts(id TEXT PRIMARY KEY,case_id TEXT,workload_generation INTEGER,kind TEXT,at INTEGER);
'''


def handle(db,x):
    op=x['op']
    if op=='request':
        workload=one(db,'SELECT * FROM workloads WHERE id=?',(x['workload'],))
        if not workload or not workload['alive'] or x['priority']<1 or x['deadline']<=x['at']:
            return {'decision':'request_denied'}
        guard=one(db,'SELECT * FROM service_guards WHERE id=?',(workload['guard_id'],))
        db.execute('INSERT INTO preemption_cases VALUES(?,?,?,?,?,?,?)',(x['id'],x['workload'],guard['id'],guard['revision'],x['priority'],x['deadline'],'requested'))
        return {'decision':'request_fixed'}
    if op=='seat':
        case=one(db,'SELECT * FROM preemption_cases WHERE id=?',(x['case'],))
        workload=one(db,'SELECT * FROM workloads WHERE id=?',(case['workload_id'],)) if case else None
        if not case or case['status']!='requested' or x['capacity']<1 or not workload or workload['domain']==x['domain']:
            return {'decision':'replacement_denied'}
        db.execute('INSERT INTO replacement_seats VALUES(?,?,?,?,?,?,?)',(x['id'],x['case'],x['node'],x['domain'],x['capacity'],x['generation'],'reserved'))
        db.execute("UPDATE preemption_cases SET status='planned' WHERE id=?",(x['case'],))
        return {'decision':'replacement_reserved'}
    if op=='ready':
        seat=one(db,'SELECT * FROM replacement_seats WHERE id=?',(x['id'],))
        if not seat or seat['status']!='reserved' or seat['generation']!=x['generation'] or not x.get('launch_receipt'):
            return {'decision':'replacement_unready'}
        db.execute("UPDATE replacement_seats SET status='ready' WHERE id=?",(x['id'],))
        return {'decision':'replacement_ready'}
    if op=='execute':
        case=one(db,'SELECT * FROM preemption_cases WHERE id=?',(x['case'],))
        workload=one(db,'SELECT * FROM workloads WHERE id=?',(case['workload_id'],)) if case else None
        guard=one(db,'SELECT * FROM service_guards WHERE id=?',(case['guard_id'],)) if case else None
        seat=one(db,"SELECT * FROM replacement_seats WHERE case_id=? AND status='ready'",(x['case'],))
        if not case or case['status']!='planned' or not workload or not guard or guard['revision']!=case['guard_revision'] or not seat or x['at']>case['deadline'] or workload['generation']!=x['generation']:
            return {'decision':'execution_denied'}
        alive=one(db,'SELECT COUNT(*) n FROM workloads WHERE guard_id=? AND alive=1',(guard['id'],))['n']
        exemption=one(db,"SELECT 1 FROM protection_grants WHERE workload_id=? AND workload_generation=? AND status='active' AND until_ts>=?",(workload['id'],workload['generation'],x['at']))
        domains={r['domain'] for r in many(db,'SELECT domain FROM workloads WHERE guard_id=? AND alive=1 AND id!=?',(guard['id'],workload['id']))}
        if (alive-1<guard['min_alive'] or len(domains)<guard['min_domains']) and not exemption:return {'decision':'protected_minimum'}
        db.execute('INSERT INTO execution_receipts VALUES(?,?,?,?,?)',(x['id'],x['case'],workload['generation'],'terminated',x['at']))
        db.execute('UPDATE workloads SET alive=0 WHERE id=?',(workload['id'],))
        db.execute("UPDATE preemption_cases SET status='executed' WHERE id=?",(x['case'],))
        return {'decision':'preempted'}
    if op=='rollback':
        case=one(db,'SELECT * FROM preemption_cases WHERE id=?',(x['case'],))
        if not case or case['status'] not in ('requested','planned'):return {'decision':'rollback_denied'}
        db.execute("UPDATE preemption_cases SET status='rolled_back' WHERE id=?",(x['case'],))
        db.execute("UPDATE replacement_seats SET status='released' WHERE case_id=?",(x['case'],))
        return {'decision':'rolled_back'}
    return {'decision':'unknown_operation'}
