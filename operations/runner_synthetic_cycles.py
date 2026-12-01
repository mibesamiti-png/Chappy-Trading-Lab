"""Two local artificial research cycles using the existing plan/review engine.

No network, AI SDK, market input, new calculator or scientific authority.
A trusted controller supplies typed decisions only when requested. Fixed
fixture measurements are shared across cycles, never recomputed on resume.
"""
import json
import os
import re

from runner_job_controller import _directory, _read, _once
from runner_private_results import _digest

SESSION='synthetic_cycle_session.local.json'
REVOKED='synthetic_cycle_revoked.local.json'


def create_session(root,session_id,issued,seconds,queue_record,*,approved=False):
    if approved is not True:
        raise ValueError('CYCLE_APPROVAL')
    if (type(session_id) is not str or re.fullmatch('[0-9a-f]{32}',session_id) is None or
            type(issued) is not int or issued<1 or type(seconds) is not int or not 1<=seconds<=1800 or
            type(queue_record) is not dict or queue_record.get('scope')!='PROPOSAL_ONLY' or
            queue_record.get('research_access')!='LOCKED' or queue_record.get('holdout')!='LOCKED'):
        raise ValueError('CYCLE_SESSION')
    root=_directory(root)
    if os.path.lexists(root/SESSION) or os.path.lexists(root/REVOKED):
        raise FileExistsError('CYCLE_ALREADY_BOUND')
    session=dict(schema=1,scope='LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY',session_id=session_id,
                 issued=issued,expires=issued+seconds,max_cycles=2,max_revisions=1,
                 queue_record=queue_record,independent_review='UNVERIFIED',
                 research_access='LOCKED',holdout='LOCKED')
    _once(root/SESSION,session)
    return session


def revoke(root):
    root=_directory(root)
    value={'session_sha256':_digest(_read(root/SESSION))}
    try:_once(root/REVOKED,value)
    except FileExistsError:
        if _read(root/REVOKED)!=value:raise ValueError('CYCLE_REVOKE_CHANGED')


def tick(root,session,runtime,*,now,authorized,execution_lock,response=None,record_io=None):
    """One bounded transition; return NEED_DECISION, SAVED, STOPPED or COMPLETE.

    No-decision ticks do not invoke an AI. Decisions are bound to exact cycle,
    stage and request hash. Saved responses are immutable; an old response is
    never silently reinterpreted as the next stage. The host must hold valid
    local scope and project access; scientific/remote scope is never inferred.
    """
    # Trusted host-only adapter; default v1 behavior remains identical.
    # Resolve defaults at call time for existing regression harnesses.
    if record_io is None:
        directory,read,once,exists=_directory,_read,_once,os.path.lexists
        mkdir=lambda path:path.mkdir(exist_ok=True)
        fixture_exists=lambda path:path.exists()
        encode_decision=json.dumps
    else:
        directory,read,once,exists=(record_io.directory,record_io.read,
                                    record_io.once,record_io.exists)
        mkdir,encode_decision=record_io.mkdir,record_io.encode_decision
        fixture_exists=record_io.exists
    with execution_lock:
        root=directory(root)
        if read(root/SESSION)!=session:
            raise ValueError('CYCLE_SESSION_CHANGED')
        def live():
            moment=now()
            return (not exists(root/REVOKED) and type(moment) is int and
                    session['issued']<=moment<session['expires'] and
                    read(root/SESSION)==session and authorized(session) is True)
        if not live():
            # Expiry stops execution; it must not erase recorded progress.
            terminal=root/'synthetic_cycle_terminal.local.json'
            completed=None
            if exists(terminal):
                saved=read(terminal)
                completed=saved.get('completed_cycles')
                if (type(completed) is not int or not 0<=completed<=2 or
                        saved.get('scope')!=session.get('scope')):
                    raise ValueError('CYCLE_TERMINAL_CHANGED')
            return dict(state='STOPPED',reason='AUTHORITY_INACTIVE',completed_cycles=completed,
                        saved_results='PRESERVED')
        if (session.get('scope')!='LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY' or
                session.get('max_cycles')!=2 or session.get('max_revisions')!=1 or
                session.get('research_access')!='LOCKED' or session.get('holdout')!='LOCKED'):
            raise ValueError('CYCLE_SCOPE')
        pr=session['queue_record']
        previous=None
        seen_questions=set()

        def finish(state,completed,reason):
            result=dict(state=state,completed_cycles=completed,reason=reason,
                        scope=session['scope'],computation='SHARED_FIXED_FIXTURE_ONLY',
                        scientific_evaluation='NOT_PERFORMED',independent_review='UNVERIFIED',
                        research_access='LOCKED',holdout='LOCKED')
            path=root/'synthetic_cycle_terminal.local.json'
            try:once(path,result)
            except FileExistsError:
                if read(path)!=result:raise ValueError('CYCLE_TERMINAL_CHANGED')
            return result

        def decision(folder,cycle,stage,context,validate):
            path=folder/(stage.lower()+'.local.json')
            if exists(path):
                saved=read(path)
                if (set(saved)!={'request_sha256','value'} or saved['request_sha256']!=_digest(context) or
                        validate(saved['value'])!=saved['value']):
                    raise ValueError('CYCLE_SAVED_CHANGED')
                return saved['value'],None
            request=dict(cycle=cycle,stage=stage,context=context,request_sha256=_digest(context))
            if response is None:return None,dict(state='NEED_DECISION',request=request,completed_cycles=cycle-1)
            if (type(response) is not dict or set(response)!={'cycle','stage','request_sha256','payload'} or
                    response['cycle']!=cycle or response['stage']!=stage or
                    response['request_sha256']!=request['request_sha256']):
                raise ValueError('CYCLE_RESPONSE_IDENTITY')
            value=validate(response['payload'])
            if not live():return None,dict(state='STOPPED',completed_cycles=cycle-1)
            once(path,dict(request_sha256=request['request_sha256'],value=value))
            return None,dict(state='SAVED',cycle=cycle,stage=stage,completed_cycles=cycle-1)

        for cycle in (1,2):
            folder=root/('synthetic_cycle_%02d'%cycle)
            mkdir(folder);directory(folder)
            def validate_plan(value):
                obj=runtime['plan_validate'](encode_decision(value),pr)
                if obj['kind'] not in ('synthetic_method','no_proposal') or obj['data_scope']!='NONE':
                    raise ValueError('CYCLE_SYNTHETIC_ONLY')
                if previous is not None and obj['kind']!='no_proposal':
                    prior=previous['response']
                    if (obj['question']!=prior['next_question'] or obj['method']!=prior['next_method'] or
                            obj['expected_evidence']!=prior['next_expected_evidence'] or
                            obj['stop_condition']!=prior['next_stop_condition'] or
                            obj['max_tests']>prior['max_tests'] or obj['budget_minutes']>prior['budget_minutes']):
                        raise ValueError('CYCLE_NEXT_PLAN_CHANGED')
                return obj
            plan,out=decision(folder,cycle,'PLAN',dict(record=pr,previous=previous),validate_plan)
            if out is not None:return out
            saved=runtime['plan_evaluate'](plan)
            if plan['kind']=='no_proposal':return finish('STOPPED',cycle-1,'NO_PROPOSAL')
            if plan['question'] in seen_questions:
                return finish('STOPPED',cycle-1,'DUPLICATE_QUESTION')
            seen_questions.add(plan['question'])
            effective_plan=plan
            cr=runtime['critique_record'](pr,saved)
            def critique(value):
                return runtime['critique_evaluate'](encode_decision(value['response']),cr,saved)
            def critique_response(payload):
                return runtime['critique_evaluate'](encode_decision(payload),cr,saved)
            # Saved evaluated values are revalidated with their raw response.
            def critique_value(value):
                return critique(value) if type(value) is dict and 'response' in value else critique_response(value)
            crit,out=decision(folder,cycle,'CRITIQUE',dict(record=cr,proposal=plan),critique_value)
            if out is not None:return out
            final=crit
            if crit['state']!='READY_FOR_OWNER_CONSIDERATION':
                rv=runtime['revision_record'](pr,saved,crit)
                def revision_value(value):
                    raw=value['response'] if type(value) is dict and 'response' in value else value
                    return runtime['revision_evaluate'](encode_decision(raw),rv,pr,saved,crit)
                revised,out=decision(folder,cycle,'REVISION',dict(record=rv,proposal=plan,critique=crit),revision_value)
                if out is not None:return out
                if revised['state']!='REASSESSMENT_REQUIRED':
                    return finish('STOPPED',cycle-1,'REVISION_STOP')
                rr=runtime['reassess_record'](pr,saved,crit,rv,revised)
                def reassess_value(value):
                    raw=value['response'] if type(value) is dict and 'response' in value else value
                    return runtime['reassess_evaluate'](encode_decision(raw),rr,revised)
                final,out=decision(folder,cycle,'REASSESS',dict(record=rr,revision=revised),reassess_value)
                if out is not None:return out
                if final['state']!='READY_FOR_OWNER_CONSIDERATION':
                    return finish('STOPPED',cycle-1,final['state'])
                effective_plan=revised['response']['proposal']
            fixture=root/'synthetic_cycle_fixture.local.json'
            claim=root/'synthetic_cycle_fixture_claim.local.json'
            expected=runtime['pilot_expected']()
            if fixture_exists(fixture):
                measurements=read(fixture)
                if measurements!=expected or read(claim)!={'protocol':runtime['PLAN_PILOT_PROTOCOL']}:
                    raise ValueError('CYCLE_FIXTURE_CHANGED')
            else:
                if response is not None:
                    raise ValueError('CYCLE_RESPONSE_ALREADY_USED')
                if not live():return dict(state='STOPPED',completed_cycles=cycle-1)
                try:once(claim,{'protocol':runtime['PLAN_PILOT_PROTOCOL']})
                except FileExistsError:raise ValueError('CYCLE_COMPUTE_UNCERTAIN')
                measurements=runtime['pilot_compare']()
                if measurements!=expected:raise ValueError('CYCLE_FIXTURE_MISMATCH')
                once(fixture,measurements)
                return dict(state='SAVED',cycle=cycle,stage='FIXED_COMPUTATION',completed_cycles=cycle-1)
            record=dict(protocol=runtime['PLAN_PILOT_PROTOCOL'],proposal_sha256=_digest(effective_plan))
            receipt=runtime['pilot_receipt'](record,measurements)
            ar=runtime['pilot_analysis_record'](pr,(record,),receipt)
            def analysis_value(value):
                raw=value['response'] if type(value) is dict and 'response' in value else value
                return runtime['pilot_analysis_evaluate'](encode_decision(raw),ar)
            analysis,out=decision(folder,cycle,'ANALYSIS',dict(record=ar,receipt=receipt,review=final),analysis_value)
            if out is not None:return out
            if analysis['state']=='CYCLE_STOPPED':
                return finish('STOPPED',cycle,'EVALUATOR_STOP')
            previous=analysis
        return finish('COMPLETE',2,'FINITE_CYCLE_BUDGET')
