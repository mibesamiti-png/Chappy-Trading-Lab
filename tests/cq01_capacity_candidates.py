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

def experiment_scope(limit,byte_limit,canonical=wire.canonical):
    # Clone the complete existing extracted fixture dependency graph so all
    # downstream record builders and replay validators use the same namespace.
    # Change limits in only the six named validators, never product source.
    scope=dict(existing.scope)
    names={'plan_validate','plan_review','critique_evaluate','revision_evaluate','reassess_evaluate','pilot_analysis_evaluate'}
    class Limits(ast.NodeTransformer):
        def visit_Constant(self,node):
            if type(node.value) is int and node.value in (300,4096,8192):
                return ast.copy_location(ast.Constant(limit if node.value==300 else 65536),node)
            return node
    tree=ast.parse(existing.SOURCE.read_text(encoding='utf-8'))
    nodes=[]
    changed=set()
    for node in tree.body:
        if isinstance(node,ast.FunctionDef) and node.name in existing.names:
            if node.name in names:
                changed.add(node.name)
                node=Limits().visit(node)
            nodes.append(node)
        elif isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in existing.constants for t in node.targets):
            nodes.append(node)
    assert changed==names
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes,type_ignores=[])),str(existing.SOURCE),'exec'),scope)
    assert scope['critique_record'].__globals__ is scope
    assert scope['revision_record'].__globals__ is scope
    assert scope['reassess_record'].__globals__ is scope
    for name in names-{'plan_review'}:
        original=scope[name]
        def bounded(raw,*a,_fn=original,**kw):
            value=json.loads(raw)
            if len(canonical(value))>byte_limit:raise ValueError('CQ_STAGE_BYTES')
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
                                    row['phase']='BEFORE_SAVE'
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
                                        row['phase']='AFTER_SAVE'
                                        nxt=f.run_tick()
                                        row['phase']='AFTER_RELOAD'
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
        # Positive controls prevent a stale validator from masquerading as
        # a candidate capacity restriction.
        for p,n in (('B600',600),('B1000',1000),('C16K',1000),('C32K',1000)):
            controls=[x for x in rows if x['profile']==p and x['length']==n and x['alphabet']=='ascii']
            self.assertEqual(len(controls),5)
            self.assertTrue(all(x['result']=='SAVED_AND_PROPAGATED' for x in controls),controls)
        self.assertTrue(all(x['result']!='SAVED_AND_PROPAGATED' for x in rows if x['profile']=='B600' and x['length']==1000))
        print('CQ01_LAB_SUMMARY '+json.dumps({'cases':len(rows),'profiles':{p:dict(Counter(x['result'] for x in rows if x['profile']==p)) for p in PROFILES},'real_ai':0,'market':0},sort_keys=True),flush=True)


class Utf8WireComparison(unittest.TestCase):
    """Fixture-only candidate encoding comparison, not a negotiated protocol.

    Reuse real synthetic stage request shapes, without modifying any product
    codec, validator, journal or grant. The candidate MAC domain and version
    are experimental identifiers, not a proposed production wire allocation.
    """
    def test_utf8_request_vectors(self):
        import copy
        import hashlib
        import hmac

        domain = b'CQ01_UTF8_FIXTURE_ONLY\x00'

        def canonical(obj):
            return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                              allow_nan=False, separators=(',', ':')).encode('utf-8')

        def mac(obj):
            return hmac.new(KEY, domain + canonical(obj), hashlib.sha256).hexdigest()

        def encode(unsigned):
            return canonical(dict(unsigned, mac=mac(unsigned)))

        def verify(raw):
            if type(raw) is not bytes or not 0 < len(raw) <= wire.LIMIT:
                raise ValueError('CQ_UTF8_SIZE')
            obj = json.loads(raw.decode('utf-8'), object_pairs_hook=wire._object,
                             parse_constant=wire._invalid_constant)
            if type(obj) is not dict or set(obj) != wire.FIELDS or obj['v'] != 2:
                raise ValueError('CQ_UTF8_ENVELOPE')
            if raw != canonical(obj):
                raise ValueError('CQ_UTF8_NONCANONICAL')
            unsigned = dict(obj)
            tag = unsigned.pop('mac')
            if type(tag) is not str or not hmac.compare_digest(tag, mac(unsigned)):
                raise ValueError('CQ_UTF8_AUTH')
            return unsigned

        # Gather the five actual first-cycle fixture decisions with the old
        # path untouched. No new execution authority or external data.
        f = fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
        f.setUp()
        try:
            baseline = {}
            for _ in range(30):
                out = f.run_tick()
                if out['state'] != 'NEED_DECISION':
                    continue
                q = out['request']
                answer = f.answer(out)
                if q['cycle'] == 1:
                    baseline[q['stage']] = copy.deepcopy(answer)
                if set(baseline) == set(STAGES):
                    break
                f.run_tick(answer)
            self.assertEqual(set(baseline), set(STAGES))
            legacy = request(1, baseline['PLAN'])
            old_raw = wire.canonical(dict(legacy, mac=wire._mac(KEY, legacy)))
            self.assertEqual(wire.verify_request(old_raw, key=KEY, pairing_id='a'*32,
                                                session_id='e'*32, now=101), legacy)
            candidate = dict(legacy, v=2)
            candidate_raw = encode(candidate)
            self.assertEqual(verify(candidate_raw), candidate)
            with self.assertRaises(ValueError):
                verify(old_raw)
            with self.assertRaises(ValueError):
                wire.verify_request(candidate_raw, key=KEY, pairing_id='a'*32,
                                    session_id='e'*32, now=101)
            with self.assertRaises(ValueError):
                verify(encode(dict(candidate, body={'response': None})).replace(
                    b'"response":null', b'"response":false'))
            with self.assertRaises(ValueError):
                verify(candidate_raw + b' ')
            with self.assertRaises(ValueError):
                verify(b'{"v":2,"v":2}')
            with self.assertRaises(UnicodeEncodeError):
                canonical({'text': '\ud800'})
            # Preserve normalization distinctions; never silently rewrite text.
            self.assertNotEqual(canonical({'text': 'é'}), canonical({'text': 'e\u0301'}))

            rows = []
            for stage in STAGES:
                for n in (600, 1000):
                    for alphabet, s in ALPHABETS.items():
                        answer = copy.deepcopy(baseline[stage])
                        for obj, k in fields(answer['payload'], stage):
                            obj[k] = sample(s, n)
                        old = request(1, answer)
                        new = dict(old, v=2)
                        old_bytes = wire.canonical(dict(old, mac=wire._mac(KEY, old)))
                        new_bytes = encode(new)
                        if len(new_bytes) <= wire.LIMIT:
                            self.assertEqual(verify(new_bytes), new)
                        else:
                            with self.assertRaisesRegex(ValueError, 'CQ_UTF8_SIZE'):
                                verify(new_bytes)
                        row = dict(stage=stage, length=n, alphabet=alphabet,
                                   ascii_bytes=len(old_bytes), utf8_bytes=len(new_bytes),
                                   ascii_fits=len(old_bytes)<=wire.LIMIT,
                                   utf8_fits=len(new_bytes)<=wire.LIMIT)
                        self.assertLessEqual(row['utf8_bytes'], row['ascii_bytes'])
                        rows.append(row)
                        print('CQ01_UTF8_REQUEST '+json.dumps(row, sort_keys=True), flush=True)
            self.assertEqual(len(rows), 50)
            self.assertTrue(any(not r['ascii_fits'] and r['utf8_fits'] for r in rows))
            # Verify the old codec remains byte-for-byte unchanged after the experiment.
            self.assertEqual(wire.canonical(dict(legacy, mac=wire._mac(KEY, legacy))), old_raw)
            print('CQ01_UTF8_SUMMARY '+json.dumps(dict(cases=len(rows),
                  ascii_fits=sum(r['ascii_fits'] for r in rows),
                  utf8_fits=sum(r['utf8_fits'] for r in rows),
                  max_ascii=max(r['ascii_bytes'] for r in rows),
                  max_utf8=max(r['utf8_bytes'] for r in rows),
                  fixture_only=True, request_only=True, real_ai=0, market=0),
                  sort_keys=True), flush=True)
        finally:
            f.doCleanups()


class Utf8StagePropagation(unittest.TestCase):
    """Measure the remaining envelopes of ten high-pressure fixture cases.

    Not a production codec, RPC or journal implementation. The legacy context
    digests deliberately remain unchanged; candidate envelope MACs are separate.
    """
    def test_utf8_save_reload_next_response(self):
        import hashlib
        import hmac
        import types

        def canonical(obj):
            return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                              allow_nan=False, separators=(',', ':')).encode('utf-8')

        class Utf8Json:
            def dumps(self, obj, **kwargs):
                kwargs.setdefault('ensure_ascii', False)
                return json.dumps(obj, **kwargs)
            def __getattr__(self, name):
                return getattr(json, name)

        def read(path):
            with path.open('rb') as stream:
                raw = stream.read(wire.LIMIT + 1)
            if len(raw) > wire.LIMIT:
                raise ValueError('CQ_UTF8_RECORD_SIZE')
            return json.loads(raw.decode('utf-8'))

        def once(path, value):
            raw = canonical(value)
            if len(raw) > wire.LIMIT:
                raise ValueError('CQ_UTF8_RECORD_SIZE')
            with path.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())

        def signed(unsigned):
            tag = hmac.new(KEY, b'CQ01_UTF8_FIXTURE_ONLY\x00' +
                           canonical(unsigned), hashlib.sha256).hexdigest()
            raw = canonical(dict(unsigned, mac=tag))
            obj = json.loads(raw.decode('utf-8'))
            self.assertEqual(obj.pop('mac'), tag)
            self.assertEqual(obj, unsigned)
            return raw

        def response(req, body):
            return signed(dict(v=2, kind='response', pairing_id=req['pairing_id'],
                session_id=req['session_id'], request_id=req['request_id'],
                request_sha256=hashlib.sha256(canonical(req)).hexdigest(),
                op=req['op'], seq=req['seq'], body=body))

        original_tick = cycles.tick
        original_canonical = wire.canonical
        rows = []
        for stage in STAGES:
            for alphabet in ('jp', 'supplementary'):
                f = fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
                f.setUp()
                try:
                    f.s = experiment_scope(65536, 32768, canonical=canonical)
                    original_compute = f.s['pilot_compare']
                    def compute():
                        f.computations += 1
                        return original_compute()
                    f.s['pilot_compare'] = compute
                    # Isolate the tick function's JSON serialization and file
                    # helpers without patching any module-level production state.
                    scope = dict(original_tick.__globals__, json=Utf8Json(),
                                 _read=read, _once=once)
                    tick = types.FunctionType(original_tick.__code__, scope,
                                              original_tick.__name__,
                                              original_tick.__defaults__)
                    tick.__kwdefaults__ = original_tick.__kwdefaults__
                    def run(answer=None):
                        return tick(f.root, f.session, f.s, now=lambda:f.now,
                            authorized=lambda _:f.allow, execution_lock=f.lock,
                            response=answer)
                    for _ in range(30):
                        out = run()
                        if out['state'] != 'NEED_DECISION':
                            continue
                        q = out['request']
                        answer = f.answer(out)
                        if q['cycle'] != 1 or q['stage'] != stage:
                            self.assertEqual(run(answer)['state'], 'SAVED')
                            continue
                        p = answer['payload']
                        for obj, k in fields(p, stage):
                            obj[k] = sample(ALPHABETS[alphabet], 1000)
                        req = dict(request(1, answer), v=2)
                        incoming = signed(req)
                        self.assertLessEqual(len(incoming), wire.LIMIT)
                        self.assertEqual(run(answer)['state'], 'SAVED')
                        path = f.root/'synthetic_cycle_01'/(stage.lower()+'.local.json')
                        saved = read(path)['value']
                        self.assertEqual(saved.get('response', saved), p)
                        self.assertEqual(path.read_bytes(), canonical(read(path)))
                        # Read the real decision through the isolated tick again.
                        nxt = run()
                        out_req = dict(request(2, None), v=2)
                        rcpt_req = dict(request(3, None), v=2, op='receipt', seq=None)
                        rcpt = dict(state='FOUND', seq=2, request_sha256='c'*64, result=nxt)
                        next_raw = response(out_req, nxt)
                        receipt_raw = response(rcpt_req, rcpt)
                        row = dict(stage=stage, alphabet=alphabet, length=1000,
                            incoming_bytes=len(incoming), saved_bytes=path.stat().st_size,
                            next_signed_bytes=len(next_raw), next_receipt_bytes=len(receipt_raw),
                            next_state=nxt['state'])
                        row['fits'] = max(row[k] for k in ('incoming_bytes','saved_bytes',
                            'next_signed_bytes','next_receipt_bytes')) <= wire.LIMIT
                        # Continue from the measured next output, rather than
                        # restarting or losing an outstanding decision.
                        self.assertTrue(row['fits'], row)
                        largest = max(row[k] for k in ('incoming_bytes','saved_bytes',
                            'next_signed_bytes','next_receipt_bytes'))
                        current = nxt
                        stages = []
                        for step in range(30):
                            probe = dict(request(10+step, None), v=2)
                            raw = response(probe, current)
                            receipt = response(dict(probe, op='receipt', seq=None),
                                dict(state='FOUND', seq=10+step, request_sha256='c'*64,
                                     result=current))
                            largest = max(largest,len(raw),len(receipt))
                            self.assertLessEqual(largest,wire.LIMIT)
                            if current['state'] in ('COMPLETE','STOPPED'):
                                break
                            if current['state']=='NEED_DECISION':
                                pending = current['request']
                                answer = f.answer(current)
                                stages.append((pending['cycle'],pending['stage']))
                                if pending['cycle']==2 and pending['stage']=='PLAN':
                                    prior = pending['context']['previous']['response']
                                    for dest,source in (('question','next_question'),
                                        ('method','next_method'),
                                        ('expected_evidence','next_expected_evidence'),
                                        ('stop_condition','next_stop_condition')):
                                        answer['payload'][dest]=prior[source]
                                raw = signed(dict(request(10+step,answer),v=2))
                                largest=max(largest,len(raw))
                                self.assertLessEqual(largest,wire.LIMIT)
                                self.assertEqual(run(answer)['state'],'SAVED')
                            current=run()
                        else:
                            self.fail('finite continuation did not terminate')
                        self.assertEqual(current['completed_cycles'],2,current)
                        self.assertEqual(current['reason'],'EVALUATOR_STOP')
                        self.assertEqual(current['research_access'],'LOCKED')
                        self.assertEqual(current['holdout'],'LOCKED')
                        self.assertEqual(f.computations,1)
                        self.assertIn((2,'ANALYSIS'),stages)
                        before={p:p.read_bytes() for p in f.root.rglob('*.json')}
                        f.s['pilot_compare']=lambda:(_ for _ in ()).throw(
                            AssertionError('no repeated calculation'))
                        self.assertEqual(run(),current)
                        self.assertEqual(before,{p:p.read_bytes() for p in f.root.rglob('*.json')})
                        row.update(full_cycles=current['completed_cycles'],
                            computations=f.computations,max_full_envelope=largest)
                        rows.append(row)
                        print('CQ01_UTF8_PROPAGATION '+json.dumps(row,sort_keys=True),flush=True)
                        print('CQ01_UTF8_FULL_CYCLE '+json.dumps(dict(stage=stage,
                            alphabet=alphabet,cycles=2,computations=1,max_bytes=largest),
                            sort_keys=True),flush=True)
                        break
                    else:
                        self.fail('stage not reached')
                finally:
                    f.doCleanups()
        self.assertEqual(len(rows),10)
        self.assertIs(cycles.tick, original_tick)
        self.assertIs(wire.canonical, original_canonical)
        print('CQ01_UTF8_PROPAGATION_SUMMARY '+json.dumps(dict(cases=len(rows),
            fits=sum(r['fits'] for r in rows), max_receipt=max(r['next_receipt_bytes'] for r in rows),
            fixture_only=True, full_cycle_cases=sum(r['full_cycles']==2 for r in rows),
            max_full_envelope=max(r['max_full_envelope'] for r in rows), real_ai=0, market=0),sort_keys=True),flush=True)


class Utf8JournalChain(unittest.TestCase):
    """Bounded artificial chain using the existing SQLite journal, isolated
    candidate codec and disposable kernel previews. No production RPC wiring.
    Previews use the exact existing fixed artificial expected-result constant,
    never the calculator; this is not a general scientific prediction or
    permission to copy live private data.
    """
    def test_chained_journal_and_capacity_preflight(self):
        import hashlib
        import hmac
        import shutil
        import tempfile
        import types
        import runner_hlt_journal as journal

        def canonical(obj):
            return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                allow_nan=False, separators=(',', ':')).encode('utf-8')

        def digest(obj):
            return hashlib.sha256(canonical(obj)).hexdigest()

        def decode(raw):
            if type(raw) is not bytes or not 0 < len(raw) <= wire.LIMIT:
                raise ValueError('CQ_UTF8_SIZE')
            obj = json.loads(raw.decode('utf-8'), object_pairs_hook=wire._object,
                             parse_constant=wire._invalid_constant)
            if type(obj) is not dict or canonical(obj)!=raw:
                raise ValueError('CQ_UTF8_CANONICAL')
            return obj

        def signed(obj):
            mac=hmac.new(KEY,b'CQ01_UTF8_FIXTURE_ONLY\x00'+canonical(obj),
                         hashlib.sha256).hexdigest()
            return canonical(dict(obj,mac=mac))

        def envelope(req, body):
            return signed(dict(v=2,kind='response',pairing_id=req['pairing_id'],
                session_id=req['session_id'],request_id=req['request_id'],
                request_sha256=digest(req),op=req['op'],seq=req['seq'],body=body))

        def check_capacity(req, result, ceiling=wire.LIMIT):
            receipt=dict(state='FOUND',seq=req['seq'],request_sha256=digest(req),result=result)
            sizes=(len(signed(req)),len(canonical(result)),len(envelope(req,result)),
                   len(envelope(dict(req,op='receipt',seq=None),receipt)))
            if max(sizes)>ceiling:
                raise ValueError('CQ_ENVELOPE_CAPACITY')
            return max(sizes)

        def clone(fn, scope):
            out=types.FunctionType(fn.__code__,scope,fn.__name__,fn.__defaults__,fn.__closure__)
            out.__kwdefaults__=fn.__kwdefaults__
            return out

        # Actual SQLite transaction/ledger functions with only the candidate
        # codec rebound. Keep all original module globals unchanged.
        jscope=dict(vars(journal),canonical=canonical,digest=digest,decode=decode)
        for name in ('_inspect','claim','save_receipt','status','receipt','accept_fresh'):
            jscope[name]=clone(getattr(journal,name),jscope)

        class Utf8Json:
            def dumps(self,obj,**kw):
                kw.setdefault('ensure_ascii',False)
                return json.dumps(obj,**kw)
            def __getattr__(self,name):
                return getattr(json,name)

        def read(path):
            return decode(path.read_bytes())

        def once(path,value):
            raw=canonical(value)
            if len(raw)>wire.LIMIT:raise ValueError('CQ_RECORD_CAPACITY')
            with path.open('xb') as stream:
                stream.write(raw);stream.flush();os.fsync(stream.fileno())

        tick=clone(cycles.tick,dict(vars(cycles),json=Utf8Json(),_read=read,_once=once))
        pair='a'*32; sid='e'*32
        rows=[]
        for alphabet,length,ceiling,forced_boundary in (('jp',600,wire.LIMIT,False),
                ('supplementary',1000,wire.LIMIT,False),('jp',600,8192,True)):
            f=fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
            f.setUp()
            try:
                # Rewrite only the disposable fixture session in candidate
                # encoding; its contents and legacy context digest stay equal.
                (f.root/cycles.SESSION).write_bytes(canonical(f.session))
                f.s=experiment_scope(65536,32768,canonical=canonical)
                original_compute=f.s['pilot_compare']
                def compute():
                    f.computations+=1
                    return original_compute()
                f.s['pilot_compare']=compute
                journal.provision(f.root,pair,sid,40)
                def run(root,runtime,answer):
                    return tick(root,f.session,runtime,now=lambda:f.now,
                        authorized=lambda _:f.allow,execution_lock=f.lock,response=answer)
                def snapshot():
                    return {str(p.relative_to(f.root)):p.read_bytes()
                            for p in f.root.rglob('*') if p.is_file()}
                def decision(out):
                    ans=f.answer(out);q=out['request'];p=ans['payload']
                    if q['cycle']==2 and q['stage']=='PLAN':
                        prior=q['context']['previous']['response']
                        for dest,src in (('question','next_question'),('method','next_method'),
                            ('expected_evidence','next_expected_evidence'),('stop_condition','next_stop_condition')):
                            p[dest]=prior[src]
                        return ans
                    for obj,k in fields(p,q['stage']):
                        # Distinct stage/cycle/key prefixes preserve changed
                        # revision fields and a different second question.
                        marker=f"{q['cycle']}:{q['stage']}:{k}:"
                        obj[k]=marker+sample(ALPHABETS[alphabet],length-len(marker))
                    return ans
                answer=None;largest=0;preview_expected_reads=0;out=None
                status='FINITE_LIMIT';rejected=''
                for seq in range(1,31):
                    req=dict(request(seq,answer),v=2)
                    before=snapshot()
                    # Isolated dry-run of the exact artificial transition
                    # followed by its next exposed context, BEFORE SQLite claim.
                    try:
                        if len(signed(req))>ceiling:raise ValueError('CQ_ENVELOPE_CAPACITY')
                        with tempfile.TemporaryDirectory() as td:
                            shadow=Path(td)/'shadow'
                            shutil.copytree(f.root,shadow)
                            def preview_compute():
                                nonlocal preview_expected_reads
                                preview_expected_reads+=1
                                # Existing fixed artificial expected result is
                                # an exact constant, not scientific work.
                                return f.s['pilot_expected']()
                            def forbidden_aggregate(*args, **kwargs):
                                raise AssertionError('preview must not aggregate')
                            rt=dict(f.s,pilot_compare=preview_compute,
                                    aggregate_session_rows=forbidden_aggregate)
                            predicted=run(shadow,rt,answer)
                            cap=check_capacity(req,predicted,ceiling)
                            follow=predicted
                            for lookahead in range(3):
                                if follow['state']!='SAVED':break
                                follow=run(shadow,rt,None)
                                cap=max(cap,check_capacity(req,follow,ceiling))
                            largest=max(largest,cap)
                    except ValueError as exc:
                        if str(exc) not in ('CQ_ENVELOPE_CAPACITY','CQ_STAGE_BYTES','CQ_RECORD_CAPACITY'):
                            raise
                        self.assertEqual(before,snapshot())
                        self.assertFalse(jscope['status'](f.root,pair,sid)['pending_claim'])
                        status='PREFLIGHT_REJECTED';rejected=str(exc)
                        break
                    self.assertEqual(before,snapshot())
                    self.assertTrue(jscope['accept_fresh'](f.root,req,now=101))
                    self.assertEqual(jscope['claim'](f.root,req,now=101,authorized=lambda:True),digest(req))
                    out=run(f.root,f.s,answer)
                    self.assertEqual(out,predicted)
                    jscope['save_receipt'](f.root,req,out)
                    self.assertEqual(jscope['receipt'](f.root,pair,sid,seq,digest(req),
                                     can_read=lambda:True)['result'],out)
                    self.assertFalse(jscope['status'](f.root,pair,sid)['pending_claim'])
                    if out['state'] in ('COMPLETE','STOPPED'):
                        self.assertEqual(out['completed_cycles'],2)
                        self.assertEqual(f.computations,1)
                        status='COMPLETE';break
                    answer=decision(out) if out['state']=='NEED_DECISION' else None
                self.assertNotEqual(status,'FINITE_LIMIT')
                self.assertLessEqual(f.computations,1)
                stat=jscope['status'](f.root,pair,sid)
                if stat['last_receipt']:
                    last=stat['last_receipt']
                    restored=jscope['receipt'](f.root,pair,sid,last['seq'],
                        last['request_sha256'],can_read=lambda:True)
                    self.assertEqual(restored['result'],out)
                    self.assertEqual(jscope['receipt'](f.root,pair,sid,last['seq'],
                        last['request_sha256'],can_read=lambda:False)['state'],'METADATA_ONLY')
                self.assertFalse(stat['pending_claim'])
                if forced_boundary:
                    self.assertEqual(status,'PREFLIGHT_REJECTED')
                    self.assertEqual(rejected,'CQ_ENVELOPE_CAPACITY')
                    self.assertGreater(stat['next_seq'],1)
                    self.assertEqual(f.computations,0)
                    self.assertEqual(preview_expected_reads,0)
                else:
                    self.assertGreater(preview_expected_reads,0)
                row=dict(alphabet=alphabet,length=length,ceiling=ceiling,
                    forced_boundary=forced_boundary,status=status,reason=rejected,
                    max_accepted_envelope=largest,committed=stat['next_seq']-1,
                    computations=f.computations,preview_computations=0,preview_expected_reads=preview_expected_reads)
                rows.append(row)
                print('CQ01_UTF8_JOURNAL_CHAIN '+json.dumps(row,sort_keys=True),flush=True)
            finally:
                f.doCleanups()
        self.assertEqual([r['status'] for r in rows],
            ['COMPLETE','COMPLETE','PREFLIGHT_REJECTED'],rows)
        self.assertIs(journal.canonical,wire.canonical)
        print('CQ01_UTF8_JOURNAL_SUMMARY '+json.dumps(dict(cases=rows,fixture_only=True,
            actual_sqlite=True,production_rpc=False,real_ai=0,market=0),sort_keys=True),flush=True)


    def test_committed_claim_without_receipt_blocks_replay(self):
        import runner_hlt_journal as journal
        f=fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
        f.setUp()
        try:
            pair='a'*32;sid='e'*32
            journal.provision(f.root,pair,sid,40)
            req=request(1,None)
            self.assertTrue(journal.accept_fresh(f.root,req,now=101))
            sha=journal.claim(f.root,req,now=101,authorized=lambda:True)
            # Simulated process loss between durable claim and receipt. Never
            # invoke kernel or auto-repair the unknown outcome.
            before={p:p.read_bytes() for p in f.root.rglob('*') if p.is_file()}
            self.assertTrue(journal.status(f.root,pair,sid)['pending_claim'])
            self.assertEqual(journal.receipt(f.root,pair,sid,1,sha,
                can_read=lambda:True)['state'],'NEEDS_REVIEW')
            self.assertFalse(journal.accept_fresh(f.root,req,now=101))
            with self.assertRaisesRegex(ValueError,'HLT_NEEDS_REVIEW'):
                journal.claim(f.root,request(2,None),now=101,authorized=lambda:True)
            self.assertEqual(before,{p:p.read_bytes() for p in f.root.rglob('*') if p.is_file()})
            self.assertEqual(f.computations,0)
            print('CQ01_PENDING_CLAIM_REPLAY_BLOCKED fixture_only legacy_journal',flush=True)
        finally:
            f.doCleanups()
