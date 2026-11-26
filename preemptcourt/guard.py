from .store import one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS service_guards(id TEXT PRIMARY KEY,tenant TEXT,service TEXT,revision INTEGER,min_alive INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS workloads(id TEXT PRIMARY KEY,guard_id TEXT,node TEXT,domain TEXT,generation INTEGER,alive INTEGER);
CREATE TABLE IF NOT EXISTS protection_grants(id TEXT PRIMARY KEY,workload_id TEXT,until_ts INTEGER,owner TEXT,platform TEXT,status TEXT);
'''


def handle(db,x):
    op=x['op']
    if op=='contract':
        old=one(db,'SELECT * FROM service_guards WHERE id=?',(x['id'],))
        if x['min_alive']<1 or (old and x['revision']<=old['revision']):return {'decision':'stale_or_invalid_guard'}
        db.execute('INSERT INTO service_guards VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,min_alive=excluded.min_alive,status=excluded.status',(x['id'],x['tenant'],x['service'],x['revision'],x['min_alive'],'active'))
        if old:
            db.execute("UPDATE preemption_cases SET status='stale_guard' WHERE guard_id=? AND guard_revision<? AND status IN ('requested','planned')",(x['id'],x['revision']))
        return {'decision':'guard_active'}
    if op=='workload':
        guard=one(db,'SELECT * FROM service_guards WHERE id=?',(x['guard'],))
        old=one(db,'SELECT * FROM workloads WHERE id=?',(x['id'],))
        if not guard or (old and x['generation']<=old['generation']):return {'decision':'stale_workload'}
        db.execute('INSERT INTO workloads VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET node=excluded.node,domain=excluded.domain,generation=excluded.generation,alive=excluded.alive',(x['id'],x['guard'],x['node'],x['domain'],x['generation'],int(x['alive'])))
        return {'decision':'workload_observed'}
    if op=='exemption':
        workload=one(db,'SELECT * FROM workloads WHERE id=?',(x['workload'],))
        if not workload or x['until']<=x['at'] or not x.get('owner') or not x.get('platform') or x['owner']==x['platform']:
            return {'decision':'exemption_denied'}
        db.execute('INSERT INTO protection_grants VALUES(?,?,?,?,?,?)',(x['id'],x['workload'],x['until'],x['owner'],x['platform'],'active'))
        return {'decision':'exemption_active'}
    if op=='evaluate':
        workload=one(db,'SELECT * FROM workloads WHERE id=?',(x['workload'],))
        if not workload or not workload['alive']:return {'decision':'workload_unavailable'}
        guard=one(db,'SELECT * FROM service_guards WHERE id=?',(workload['guard_id'],))
        alive=one(db,'SELECT COUNT(*) n FROM workloads WHERE guard_id=? AND alive=1',(workload['guard_id'],))['n']
        exemption=one(db,"SELECT 1 FROM protection_grants WHERE workload_id=? AND status='active' AND until_ts>=?",(x['workload'],x['at']))
        if alive-1<guard['min_alive'] and not exemption:return {'decision':'protected_minimum'}
        return {'decision':'interruptible','guard_revision':guard['revision']}
    return {'decision':'unknown_operation'}
