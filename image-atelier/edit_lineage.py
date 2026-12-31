"""Derive edit ancestry from local output IDs, never from a client-supplied parent job."""
import uuid


def root(ident):
    return dict(series_id=uuid.uuid5(uuid.NAMESPACE_URL,'image-atelier:series:'+ident).hex,
                root_id=ident,step=0,job_id=None,index=None,parent_job_id=None,parent_id=None)


def output(store, ident, parent, producer):
    job_id,index=producer
    if not parent:
        return {**root(ident),'job_id':job_id,'index':index}
    source=store.meta(parent)
    previous=ancestry(store,source)
    return dict(series_id=previous['series_id'],root_id=previous['root_id'],
                step=previous['step']+1,job_id=job_id,index=index,
                parent_job_id=previous['job_id'],parent_id=parent,
                parent_index=previous['index'],parent_kind=source['kind'])


def ancestry(store, asset):
    if 'lineage' in asset:
        return asset['lineage']
    if asset['kind'] not in ('raw','composite'):
        return root(asset['id'])
    # Read-only fallback for pre-Phase-4 outputs. Avoid scanning jobs for new series.
    with store.lock:
        rows=store.db.execute("""
            SELECT json_extract(j.body,'$.id'),json_extract(o.value,'$.id'),
                   json_extract(o.value,'$.kind'),json_extract(o.value,'$.parent')
            FROM jobs j, json_each(j.body,'$.outputs') o
            WHERE json_extract(o.value,'$.kind') IN ('raw','composite')
            ORDER BY j.rowid, o.key
        """).fetchall()
    by_id={}
    counts={}
    for job_id,ident,kind,parent in rows:
        key=(job_id,kind)
        index=counts.get(key,0)
        counts[key]=index+1
        by_id[ident]=(job_id,index,parent,kind)
    current=asset['id']
    job,index,parent,_=by_id.get(current,(None,None,asset.get('parent'),None))
    parent_job,parent_index,_,parent_kind=by_id.get(parent,(None,None,None,None))
    seen=set()
    while current in by_id and by_id[current][2] and current not in seen:
        seen.add(current)
        current=by_id[current][2]
    return {**root(current),'step':len(seen),'job_id':job,'index':index,'parent_id':parent,
            'parent_job_id':parent_job,'parent_index':parent_index,'parent_kind':parent_kind}
