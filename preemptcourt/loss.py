from .store import one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS loss_windows(id TEXT PRIMARY KEY,case_id TEXT,start_at INTEGER,end_at INTEGER,tenant TEXT,liable TEXT,status TEXT,last_at INTEGER,remaining_pct INTEGER,weighted_units INTEGER);
CREATE TABLE IF NOT EXISTS credit_receipts(id TEXT PRIMARY KEY,window_id TEXT,amount INTEGER,actor TEXT,status TEXT);
CREATE TABLE IF NOT EXISTS restoration_receipts(id TEXT PRIMARY KEY,window_id TEXT,workload_id TEXT,at INTEGER,restored_pct INTEGER,status TEXT);
'''


def handle(db,x):
    op=x['op']
    if op=='open':
        case=one(db,'SELECT * FROM preemption_cases WHERE id=?',(x['case'],))
        if not case or case['status']!='executed':return {'decision':'unexecuted_case'}
        execution=one(db,"SELECT MIN(at) at FROM execution_receipts WHERE case_id=? AND kind='terminated'",(x['case'],))
        if not execution or execution['at'] is None or x['at']!=execution['at']:return {'decision':'invalid_loss_start'}
        guard=one(db,'SELECT * FROM service_guards WHERE id=?',(case['guard_id'],))
        receipt=one(db,"SELECT workload_generation FROM execution_receipts WHERE case_id=? AND kind='terminated' ORDER BY at LIMIT 1",(x['case'],))
        exemption=one(db,"SELECT 1 FROM protection_grants WHERE workload_id=? AND workload_generation=? AND status='active' AND until_ts>=?",(case['workload_id'],receipt['workload_generation'],execution['at']))
        liable='authorized' if exemption else 'platform'
        db.execute('INSERT INTO loss_windows VALUES(?,?,?,?,?,?,?,?,?,?)',(x['id'],x['case'],x['at'],None,guard['tenant'],liable,'open',x['at'],100,0))
        return {'decision':'loss_open','liable':liable}
    if op=='restore':
        window=one(db,'SELECT * FROM loss_windows WHERE id=?',(x['window'],))
        workload=one(db,'SELECT * FROM workloads WHERE id=?',(x['workload'],))
        case=one(db,'SELECT * FROM preemption_cases WHERE id=?',(window['case_id'],)) if window else None
        pct=x.get('restored_pct',100)
        if not window or window['status'] not in ('open','partial') or not workload or not case or case['workload_id']!=workload['id'] or x['at']<window['last_at'] or not x.get('launch_receipt') or not 0<pct<=window['remaining_pct']:
            return {'decision':'restore_denied'}
        db.execute('INSERT INTO restoration_receipts VALUES(?,?,?,?,?,?)',(x['id'],x['window'],x['workload'],x['at'],pct,'valid'))
        remaining=window['remaining_pct']-pct
        weighted=window['weighted_units']+(x['at']-window['last_at'])*window['remaining_pct']
        if remaining==0:db.execute('UPDATE workloads SET alive=1,generation=generation+1 WHERE id=?',(x['workload'],))
        db.execute('UPDATE loss_windows SET last_at=?,remaining_pct=?,weighted_units=?,end_at=?,status=? WHERE id=?',(x['at'],remaining,weighted,x['at'] if remaining==0 else None,'restored' if remaining==0 else 'partial',x['window']))
        return {'decision':'restored' if remaining==0 else 'partially_restored','remaining_pct':remaining}
    if op=='assess':
        window=one(db,'SELECT * FROM loss_windows WHERE id=?',(x['window'],))
        if not window or window['status']!='restored' or x['rate']<1 or x['cap']<1:return {'decision':'assessment_denied'}
        amount=min(window['weighted_units']*x['rate']//100,x['cap'])
        if amount<=0:return {'decision':'no_compensable_loss'}
        return {'decision':'assessed','amount':amount,'liable':window['liable']}
    if op=='settle':
        assessed=handle(db,{'op':'assess','window':x['window'],'rate':x['rate'],'cap':x['cap']})
        if assessed['decision']!='assessed' or assessed['amount']!=x['amount'] or not x.get('actor'):
            return {'decision':'settlement_denied'}
        if one(db,"SELECT 1 FROM credit_receipts WHERE window_id=? AND status='paid'",(x['window'],)):
            return {'decision':'already_paid'}
        db.execute('INSERT INTO credit_receipts VALUES(?,?,?,?,?)',(x['id'],x['window'],x['amount'],x['actor'],'paid'))
        return {'decision':'paid','amount':x['amount']}
    if op=='reverse':
        receipt=one(db,'SELECT * FROM credit_receipts WHERE id=?',(x['id'],))
        if not receipt or receipt['status']!='paid' or not x.get('reason'):return {'decision':'reversal_denied'}
        db.execute("UPDATE credit_receipts SET status='reversed' WHERE id=?",(x['id'],))
        return {'decision':'reversed'}
    return {'decision':'unknown_operation'}
