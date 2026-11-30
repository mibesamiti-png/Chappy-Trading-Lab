"""CQ1 experimental capacity harness. Never loaded by the released runner.
Only existing fixed artificial fixture; no API, market, publication or new real grant.
Candidate settings are measurements, not approved protocol limits.
"""
import ast
import json
import os
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
import test_runner_zip_synthetic_cycles as fixture
import test_runner_zip_plan_proposals as existing
import runner_synthetic_cycles as cycles
import runner_hlt_wire as wire

STAGES=('PLAN','CRITIQUE','REVISION','REASSESS','ANALYSIS')
ALPHABETS={'ascii':'a','jp':'判','supplementary':'😀','combining':'e\u0301','escaped':'"\\'}
PROFILES={'B600':(600,65536),'B1000':(1000,65536),'C16K':(65536,16384),'C32K':(65536,32768)}
KEY=b'x'*32

def fields(p,stage):
    if stage=='PLAN':return [(p,k) for k in existing.scope['PLAN_FIELDS']]
    if stage in ('CRITIQUE','REASSESS'):
        return [(v,'evidence') for v in p['assessments'].values()]+[(p,'improvement' if stage=='CRITIQUE' else 'conclusion')]
    if stage=='REVISION':
        return [(p['proposal'],k) for k in existing.scope['PLAN_FIELDS'] if k!='question']+[(p['responses'],k) for k in p['responses']]
    return [(p,k) for k in ('interpretation','limitations','next_question','next_method','next_expected_evidence','next_stop_condition') if p[k]]

def experiment_scope(limit,byte_limit):
    # Clone only the existing validator functions into an isolated namespace.
    # Original source and runtime globals remain unchanged.
    scope=dict(existing.scope)
    names={'plan_validate','plan_review','critique_evaluate','revision_evaluate','reassess_evaluate','pilot_analysis_evaluate'}
    class Limits(ast.NodeTransformer):
        def visit_Constant(self,node):
            if type(node.value) is int and node.value in (300,4096,8192):
                return ast.copy_location(ast.Constant(limit if node.value==300 else 65536),node)
            return node
    tree=ast.parse(existing.SOURCE.read_text(encoding='utf-8'))
    nodes=[Limits().visit(n) for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
    assert len(nodes)==6
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes,type_ignores=[])),str(existing.SOURCE),'exec'),scope)
    for name in names-{'plan_review'}:
        original=scope[name]
        def bounded(raw,*a,_fn=original,**kw):
            value=json.loads(raw)
            if len(wire.canonical(value))>byte_limit:raise ValueError('CQ_STAGE_BYTES')
            return _fn(raw,*a,**kw)
        scope[name]=bounded
    return scope

def sample(s,n):
    # Preserve distinct semantic markers, including a caveat at the end.
    prefix='ROOT_CAUSE / COUNTEREXAMPLE / ACTION / '
    suffix=' / UNCERTAINTY'
    middle=n-len(prefix)-len(suffix)
    return prefix+(s*((middle+len(s)-1)//len(s)))[:middle]+suffix

def request(seq,response):
    return dict(v=1,kind='request',pairing_id='a'*32,session_id='e'*32,
        request_id='%032x'%seq,issued=101,op='tick',seq=seq,body={'response':response})

class CapacityCandidates(unittest.TestCase):
    def test_candidates(self):
        rows=[]
        for profile,(limit,byte_limit) in PROFILES.items():
            for stage in STAGES:
                for n in (600,1000):
                    for alphabet,s in ALPHABETS.items():
                        f=fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
                        f.setUp()
                        try:
                            f.s=experiment_scope(limit,byte_limit)
                            original=f.s['pilot_compare']
                            def compute():
                                f.computations+=1
                                return original()
                            f.s['pilot_compare']=compute
                            def once(path,value):
                                raw=json.dumps(value,sort_keys=True,ensure_ascii=True,allow_nan=False).encode()
                                if len(raw)>65536:raise ValueError('CQ_RECORD_BYTES')
                                with path.open('xb') as stream:
                                    stream.write(raw);stream.flush();os.fsync(stream.fileno())
                            def read(path):
                                with path.open('rb') as stream:raw=stream.read(65537)
                                if len(raw)>65536:raise ValueError('CQ_RECORD_BYTES')
                                return json.loads(raw)
                            row=dict(profile=profile,stage=stage,length=n,alphabet=alphabet)
                            with patch.object(cycles,'_read',side_effect=read),patch.object(cycles,'_once',side_effect=once):
                                for _ in range(30):
                                    out=f.run_tick()
                                    if out['state']!='NEED_DECISION':continue
                                    q=out['request'];answer=f.answer(out)
                                    if q['stage']!=stage or q['cycle']!=1:
                                        f.run_tick(answer);continue
                                    p=answer['payload'];selected=fields(p,stage)
                                    for obj,k in selected:obj[k]=sample(s,n)
                                    row['fields']=len(selected)
                                    row['payload_ascii_bytes']=len(wire.canonical(p))
                                    row['payload_utf8_bytes']=len(json.dumps(p,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
                                    req=request(1,answer)
                                    row['signed_tick_bytes']=len(wire.canonical(dict(req,mac='c'*64)))
                                    before={x:x.read_bytes() for x in f.root.rglob('*.json')}
                                    try:
                                        if row['signed_tick_bytes']>wire.LIMIT:raise ValueError('CQ_WIRE_BYTES')
                                        result=f.run_tick(answer)
                                        self.assertEqual(result['state'],'SAVED')
                                        path=f.root/('synthetic_cycle_%02d'%q['cycle'])/(stage.lower()+'.local.json')
                                        saved=read(path)['value']
                                        self.assertEqual(saved.get('response',saved),p)
                                        for obj,k in fields(saved.get('response',saved),stage):
                                            if len(obj[k])==n:
                                                self.assertTrue(obj[k].startswith('ROOT_CAUSE'))
                                                self.assertTrue(obj[k].endswith('UNCERTAINTY'))
                                        row['saved_bytes']=path.stat().st_size
                                        nxt=f.run_tick()
                                        row['next_state']=nxt['state']
                                        response=wire.sign_response(request(2,None),nxt,key=KEY)
                                        receipt_req=dict(request(3,None),op='receipt',seq=None)
                                        receipt=wire.sign_response(receipt_req,dict(state='FOUND',seq=2,request_sha256='c'*64,result=nxt),key=KEY)
                                        row.update(result='SAVED_AND_PROPAGATED',next_signed_bytes=len(response),next_receipt_bytes=len(receipt))
                                    except ValueError as exc:
                                        row['result']=str(exc)
                                        row['source_changed']=any(not x.exists() or x.read_bytes()!=v for x,v in before.items()) or any(x not in before for x in f.root.rglob('*.json'))
                                    row['computations']=f.computations
                                    rows.append(row)
                                    print('CQ01_LAB_CASE '+json.dumps(row,sort_keys=True),flush=True)
                                    break
                                else:self.fail('stage not reached')
                        finally:f.doCleanups()
        self.assertEqual(len(rows),200)
        self.assertTrue(any(x['result']=='SAVED_AND_PROPAGATED' for x in rows))
        self.assertTrue(any(x['result']!='SAVED_AND_PROPAGATED' for x in rows))
        print('CQ01_LAB_SUMMARY '+json.dumps({'cases':len(rows),'profiles':{p:dict(Counter(x['result'] for x in rows if x['profile']==p)) for p in PROFILES},'real_ai':0,'market':0},sort_keys=True),flush=True)
