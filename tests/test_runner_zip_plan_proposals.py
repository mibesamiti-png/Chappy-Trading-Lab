"""AI proposal mailbox: fixed budget and non-executable draft."""
import ast
import hashlib
import math
import json
import os
import re
import tempfile
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'control_queue_summary','job_snapshot','job_decision','handoff_job_allowed','handoff_job_record','resume_read','handoff_job_text','handoff_request_id','handoff_result_template','handoff_result_validate','handoff_result_evaluate','handoff_result_saved','handoff_result_import','handoff_result_text','job_mail_body','job_mail_scan','job_mail_exchange','followup_write_once','plan_record','plan_template','plan_body','plan_validate','plan_evaluate','plan_saved','plan_scan','plan_exchange','plan_summary','plan_display','plan_review','plan_review_saved','plan_review_store','critique_record','critique_template','critique_body','critique_evaluate','critique_saved','critique_scan','critique_exchange','critique_display','revision_record','revision_template','revision_body','revision_evaluate','revision_saved','revision_scan','revision_context','revision_exchange','revision_display','reassess_record','reassess_template','reassess_body','reassess_evaluate','reassess_saved','reassess_scan','reassess_context','reassess_exchange','reassess_display','aggregate_session_rows','pilot_digest','pilot_context','pilot_remote','pilot_expected','pilot_compare','pilot_receipt','pilot_saved','pilot_execute','pilot_display','pilot_analysis_record','pilot_analysis_template','pilot_analysis_body','pilot_analysis_evaluate','pilot_analysis_saved','pilot_analysis_context','pilot_analysis_scan','pilot_analysis_exchange','pilot_analysis_display','remote_ready_record','remote_command_template','remote_ready_body','remote_parse_command','remote_expected','remote_compute','remote_result','remote_scan','remote_post_once','remote_tick','remote_listen','seq_record','seq_template','seq_ready_body','seq_parse','seq_observations','seq_receipt','seq_body','seq_scan','seq_post','seq_tick','seq_listen','seq_batch_path','seq_message_fingerprint','seq_batch_partition','seq_batch_closed','seq_service_tick','seq_service_listen','seq_stats_validate','seq_stats_observations','describe_session_horizon','auto_remote_record','auto_remote_read','auto_remote_save','auto_remote_enable','auto_remote_disable','auto_remote_tick'}
constants={'CONTROL_IDS','JOB_MODES','HANDOFF_JOB_FILE','HANDOFF_JOB_CONTRACT','HANDOFF_RESULT_FILE','HANDOFF_CHECKS','HANDOFF_CHECK_LABELS','DUAL_BASE','MAIL_POST','MAIL_GET','MAIL_REQUEST','MAIL_RESULT','PLAN_REQUEST_FILE','PLAN_RESULT_FILE','PLAN_REQUEST','PLAN_RESULT','PLAN_FIELDS','PLAN_KINDS','PLAN_REVIEW_FILE','PLAN_REVIEW_AXES','CRITIQUE_REQUEST_FILE','CRITIQUE_RESULT_FILE','CRITIQUE_REQUEST','CRITIQUE_RESULT','REVISION_REQUEST_FILE','REVISION_RESULT_FILE','REVISION_REQUEST','REVISION_RESULT','REASSESS_REQUEST_FILE','REASSESS_RESULT_FILE','REASSESS_REQUEST','REASSESS_RESULT','PLAN_PILOT_START','PLAN_PILOT_RESULT','PLAN_PILOT_PROTOCOL','RESEARCH_HORIZONS','PILOT_ANALYSIS_REQUEST_FILE','PILOT_ANALYSIS_RESULT_FILE','PILOT_ANALYSIS_REQUEST','PILOT_ANALYSIS_RESULT','REMOTE_READY','REMOTE_COMMAND','REMOTE_RESULT','REMOTE_READY_FILE','REMOTE_CLAIM_FILE','REMOTE_RESULT_FILE','REMOTE_POST_FILE','REMOTE_READY_POST_FILE','REMOTE_OWNER_ID','REMOTE_OPERATION','SEQ_READY','SEQ_COMMAND','SEQ_RESULT','SEQ_FILE','SEQ_LIMIT','SEQ_OPS','SEQ_SERVICE_BATCHES','SEQ_CLOSED','SEQ_OPS_LEGACY','SEQ_STATS','AUTO_REMOTE_FILE','AUTO_REMOTE_SECONDS','AUTO_REMOTE_OPS'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,hashlib=hashlib,json=json,os=os,re=re,time=time,math=math,atomic=lambda p,data:p.write_bytes(data),local_folder=lambda x:Path(x))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent=Path(tmp.name)
        tasks=[dict(id='CTL-%03d'%i,priority=i,status='completed') for i in range(1,7)]
        tasks[0]['status']='blocked'
        tasks[4]['decision']='no_go_for_new_predictive_models_on_this_branch'
        tasks[5]['status']='approval_required'
        q=dict(schema_version=1,revision=2,holdout=dict(year=2026,status='locked'),tasks=tasks)
        lease=dict(schema_version=1,status='idle',owner=None,task_ids=[],expires_utc=None)
        self.live=scope['job_snapshot'](q,lease)
        scope['job_fetch']=lambda api:self.live
        self.record=scope['plan_record'](self.live)
        self.comments=[]
        self.posts=0
    def api(self,endpoint,method='GET',body=None):
        if endpoint==scope['MAIL_GET'] and method=='GET':
            return self.comments[:]
        if endpoint==scope['MAIL_POST'] and method=='POST':
            self.posts+=1
            self.comments.append(dict(id=len(self.comments)+1,body=body['body'],author_association='OWNER'))
            return self.comments[-1]
        raise AssertionError(endpoint)
    def exchange(self,action,approved=True):
        return scope['plan_exchange'](self.parent,self.api,action,approved)
    def proposal(self):
        obj=scope['plan_template'](self.record)
        obj.update(kind='synthetic_method',question='How is a known synthetic bias represented?',novelty='Compare a distinct fixture',method='Bounded invented data comparison',expected_evidence='Expected error classification',stop_condition='Stop after mismatch or fixed budget',budget_minutes=10,max_tests=2,prior_tasks=['CTL-002'])
        return obj
    def reply(self,obj,author='OWNER'):
        self.comments.append(dict(id=len(self.comments)+1,author_association=author,body=scope['PLAN_RESULT']+json.dumps(obj)))
    def test_roundtrip_review_only_and_reuse(self):
        self.assertEqual(self.exchange('send')[0],'SENT')
        self.assertEqual(self.exchange('send')[0],'SENT')
        self.assertEqual(self.posts,1)
        self.assertEqual(self.exchange('receive')[0],'WAITING')
        obj=self.proposal()
        self.reply(obj)
        self.assertEqual(self.exchange('receive')[0],'SAVED')
        saved=scope['plan_saved'](self.parent,self.record)
        self.assertEqual(saved['proposal'],obj)
        self.assertEqual(saved['dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(saved['research_access'],'LOCKED')
        self.assertEqual(saved['state'],'OWNER_SCOPE_AND_NOVELTY_REVIEW')
        self.assertIn(obj['question'],scope['plan_display'](saved))
        self.assertEqual(self.exchange('receive')[0],'SAVED')
    def test_no_proposal_stops(self):
        self.exchange('send')
        self.reply(scope['plan_template'](self.record))
        self.exchange('receive')
        self.assertEqual(scope['plan_saved'](self.parent,self.record)['state'],'NO_PROPOSAL_STOP')
    def test_invalid_scope_and_budget(self):
        for changes in (dict(kind='predictive'),dict(data_scope='HOLDOUT'),dict(budget_minutes=31),dict(max_tests=4),dict(prior_tasks=['CTL-006']),dict(question=''),dict(method='line\nbreak')):
            obj=self.proposal()
            obj.update(changes)
            with self.assertRaises(ValueError):
                scope['plan_validate'](json.dumps(obj),self.record)
    def test_descriptive_scope_is_draft_only(self):
        obj=self.proposal()
        obj.update(kind='descriptive_research',data_scope='PRE2026_DESCRIPTIVE_ONLY')
        result=scope['plan_evaluate'](scope['plan_validate'](json.dumps(obj),self.record))
        self.assertEqual(result['dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['holdout'],'LOCKED')
    def test_no_approval_busy_or_missing_request(self):
        with self.assertRaises(ValueError):
            self.exchange('send',False)
        with self.assertRaises(ValueError):
            self.exchange('receive')
        self.live=dict(self.live,remote='OBSERVED_ACTIVE_STOP')
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)
    def test_bad_identity_and_untrusted(self):
        self.exchange('send')
        obj=self.proposal()
        obj['request_id']='0'*64
        self.reply(obj)
        with self.assertRaises(ValueError):
            self.exchange('receive')
        self.comments.pop()
        self.reply(self.proposal(),'NONE')
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_duplicate_response_rejected(self):
        self.exchange('send')
        self.reply(self.proposal())
        self.reply(self.proposal())
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_remote_orphan(self):
        self.comments.append(dict(id=1,author_association='OWNER',body=scope['plan_body'](self.record)))
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)

    def assessments(self,status='supported'):
        return {axis:dict(status=status,evidence='Reviewer checked a bounded fixture') for axis in scope['PLAN_REVIEW_AXES']}

    def test_review_all_supported_not_authorization(self):
        result=scope['plan_review'](scope['plan_evaluate'](self.proposal()),self.assessments())
        self.assertEqual(result['state'],'READY_FOR_OWNER_CONSIDERATION')
        self.assertEqual(result['dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['research_access'],'LOCKED')
        self.assertEqual(result['holdout'],'LOCKED')

    def test_review_uncertain_and_failed_veto(self):
        saved=scope['plan_evaluate'](self.proposal())
        assessments=self.assessments()
        assessments['novelty']['status']='uncertain'
        self.assertEqual(scope['plan_review'](saved,assessments)['state'],'EVIDENCE_REQUIRED')
        assessments['stop_conditions']['status']='failed'
        self.assertEqual(scope['plan_review'](saved,assessments)['state'],'REVISION_REQUIRED')

    def test_review_missing_and_blank_rejected(self):
        saved=scope['plan_evaluate'](self.proposal())
        assessments=self.assessments()
        del assessments['novelty']
        with self.assertRaises(ValueError):
            scope['plan_review'](saved,assessments)
        assessments=self.assessments()
        assessments['novelty']['evidence']=''
        with self.assertRaises(ValueError):
            scope['plan_review'](saved,assessments)

    def test_review_no_proposal_rejected(self):
        with self.assertRaises(ValueError):
            scope['plan_review'](scope['plan_evaluate'](scope['plan_template'](self.record)),self.assessments())

    def test_review_immutable_and_bound_to_proposal(self):
        saved=scope['plan_evaluate'](self.proposal())
        self.assertIsNone(scope['plan_review_saved'](self.parent,saved))
        expected=scope['plan_review_store'](self.parent,saved,self.assessments())
        self.assertEqual(scope['plan_review_store'](self.parent,saved,self.assessments()),expected)
        with self.assertRaises(ValueError):
            scope['plan_review_store'](self.parent,saved,self.assessments('failed'))
        other=self.proposal()
        other['question']='A changed question'
        with self.assertRaises(ValueError):
            scope['plan_review_saved'](self.parent,scope['plan_evaluate'](other))

    def setup_critique(self):
        self.exchange('send')
        self.reply(self.proposal())
        self.exchange('receive')
        saved=scope['plan_saved'](self.parent,self.record)
        rec=scope['critique_record'](self.record,saved)
        return saved,rec

    def critique_exchange(self,action,approved=True):
        return scope['critique_exchange'](self.parent,self.api,action,approved)

    def critique_response(self,rec):
        obj=scope['critique_template'](rec)
        obj['assessments']=self.assessments('supported')
        obj['assessments']['novelty']['status']='uncertain'
        obj['improvement']='Check the unpublished prior work before making a novelty claim.'
        return obj

    def critique_reply(self,obj,author='OWNER'):
        self.comments.append(dict(id=len(self.comments)+1,author_association=author,body=scope['CRITIQUE_RESULT']+json.dumps(obj)))

    def test_critique_roundtrip(self):
        saved,rec=self.setup_critique()
        self.assertEqual(self.critique_exchange('send')[0],'SENT')
        self.assertEqual(self.critique_exchange('send')[0],'SENT')
        self.assertEqual(self.posts,2)
        self.assertEqual(self.critique_exchange('receive')[0],'WAITING')
        self.critique_reply(self.critique_response(rec))
        self.assertEqual(self.critique_exchange('receive')[0],'SAVED')
        result=scope['critique_saved'](self.parent,rec,saved)
        self.assertEqual(result['state'],'EVIDENCE_REQUIRED')
        self.assertEqual(result['dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['holdout'],'LOCKED')
        self.assertIn('独立性・内容は未検証',scope['critique_display'](result))
        self.assertIsNone(scope['plan_review_saved'](self.parent,saved))

    def test_critique_no_local_evidence_publication(self):
        saved,rec=self.setup_critique()
        assessment=self.assessments()
        assessment['novelty']['evidence']='PRIVATE_SENTINEL'
        scope['plan_review_store'](self.parent,saved,assessment)
        self.critique_exchange('send')
        self.assertNotIn('PRIVATE_SENTINEL',self.comments[-1]['body'])
        self.assertNotIn(saved['proposal']['question'],self.comments[-1]['body'])

    def test_critique_invalid_identity_or_improvement(self):
        saved,rec=self.setup_critique()
        for key,val in [('request_id','0'*64),('proposal_sha256','0'*64),('improvement',''),('improvement','bad\nline')]:
            obj=self.critique_response(rec)
            obj[key]=val
            with self.assertRaises(ValueError):
                scope['critique_evaluate'](json.dumps(obj),rec,saved)

    def test_critique_duplicate_and_untrusted_rejected(self):
        saved,rec=self.setup_critique()
        self.critique_exchange('send')
        self.critique_reply(self.critique_response(rec),'NONE')
        with self.assertRaises(ValueError):
            self.critique_exchange('receive')
        self.comments.pop()
        self.critique_reply(self.critique_response(rec))
        self.critique_reply(self.critique_response(rec))
        with self.assertRaises(ValueError):
            self.critique_exchange('receive')

    def test_critique_remote_proposal_changed(self):
        saved,rec=self.setup_critique()
        other=self.proposal()
        other['question']='Changed public proposal'
        self.comments[-1]['body']=scope['PLAN_RESULT']+json.dumps(other)
        with self.assertRaises(ValueError):
            self.critique_exchange('send')
        self.assertEqual(self.posts,1)

    def test_critique_no_approval_or_request(self):
        saved,rec=self.setup_critique()
        with self.assertRaises(ValueError):
            self.critique_exchange('send',False)
        with self.assertRaises(ValueError):
            self.critique_exchange('receive')
        self.assertEqual(self.posts,1)

    def test_critique_no_proposal(self):
        self.exchange('send')
        self.reply(scope['plan_template'](self.record))
        self.exchange('receive')
        with self.assertRaises(ValueError):
            self.critique_exchange('send')
        self.assertEqual(self.posts,1)

    def setup_revision(self):
        saved,cr=self.setup_critique()
        self.critique_exchange('send')
        self.critique_reply(self.critique_response(cr))
        self.critique_exchange('receive')
        crit=scope['critique_saved'](self.parent,cr,saved)
        record=scope['revision_record'](self.record,saved,crit)
        return saved,crit,record

    def revision_exchange(self,action,approved=True):
        return scope['revision_exchange'](self.parent,self.api,action,approved)

    def revision_response(self,saved,crit,record):
        obj=scope['revision_template'](record,self.record,crit)
        obj['proposal']=dict(saved['proposal'])
        obj['proposal']['method']='Check known prior work before running the bounded fixture.'
        obj['responses']['novelty']='Novelty remains unverified pending prior evidence.'
        return obj

    def revision_reply(self,obj,author='OWNER'):
        self.comments.append(dict(id=len(self.comments)+1,author_association=author,body=scope['REVISION_RESULT']+json.dumps(obj)))

    def test_revision_roundtrip_preserves_sources_and_locks(self):
        saved,crit,rec=self.setup_revision()
        self.assertEqual(self.revision_exchange('send')[0],'SENT')
        self.assertEqual(self.revision_exchange('send')[0],'SENT')
        self.assertEqual(self.posts,3)
        self.assertEqual(self.revision_exchange('receive')[0],'WAITING')
        self.revision_reply(self.revision_response(saved,crit,rec))
        self.assertEqual(self.revision_exchange('receive')[0],'SAVED')
        self.assertEqual(self.revision_exchange('send')[0],'SAVED')
        result=scope['revision_saved'](self.parent,rec,self.record,saved,crit)
        self.assertEqual(result['state'],'REASSESSMENT_REQUIRED')
        self.assertEqual(result['dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['holdout'],'LOCKED')
        self.assertEqual(result['research_access'],'LOCKED')
        self.assertEqual(scope['plan_saved'](self.parent,self.record),saved)
        cr=scope['critique_record'](self.record,saved)
        self.assertEqual(scope['critique_saved'](self.parent,cr,saved),crit)
        self.assertIn('未検証',scope['revision_display'](result))

    def test_revision_budget_and_scope_no_expansion(self):
        saved,crit,rec=self.setup_revision()
        for key,val in [('budget_minutes',11),('max_tests',3),('kind','synthesis'),('data_scope','PRE2026_DESCRIPTIVE_ONLY')]:
            obj=self.revision_response(saved,crit,rec)
            obj['proposal'][key]=val
            with self.assertRaises(ValueError):
                scope['revision_evaluate'](json.dumps(obj),rec,self.record,saved,crit)

    def test_revision_identity_and_missing_axis(self):
        saved,crit,rec=self.setup_revision()
        for key,val in [('critique_sha256','0'*64),('proposal_sha256','0'*64),('revision',2),('request_id','0'*64),('responses',{})]:
            obj=self.revision_response(saved,crit,rec)
            obj[key]=val
            with self.assertRaises(ValueError):
                scope['revision_evaluate'](json.dumps(obj),rec,self.record,saved,crit)

    def test_revision_unchanged_text_rejected(self):
        saved,crit,rec=self.setup_revision()
        obj=self.revision_response(saved,crit,rec)
        obj['proposal']=saved['proposal']
        with self.assertRaises(ValueError):
            scope['revision_evaluate'](json.dumps(obj),rec,self.record,saved,crit)

    def test_revision_explicit_stop(self):
        saved,crit,rec=self.setup_revision()
        self.revision_exchange('send')
        obj=self.revision_response(saved,crit,rec)
        obj['proposal']=scope['plan_template'](self.record)
        self.revision_reply(obj)
        self.revision_exchange('receive')
        self.assertEqual(scope['revision_saved'](self.parent,rec,self.record,saved,crit)['state'],'REVISION_STOP')
        self.assertEqual(self.revision_exchange('send')[0],'SAVED')
        self.assertEqual(self.posts,3)

    def test_revision_wrong_author_duplicate(self):
        saved,crit,rec=self.setup_revision()
        self.revision_exchange('send')
        obj=self.revision_response(saved,crit,rec)
        self.revision_reply(obj,'NONE')
        with self.assertRaises(ValueError):
            self.revision_exchange('receive')
        self.comments.pop()
        self.revision_reply(obj)
        self.revision_reply(obj)
        with self.assertRaises(ValueError):
            self.revision_exchange('receive')

    def test_revision_remote_critique_changed(self):
        saved,crit,rec=self.setup_revision()
        other=dict(crit['response'])
        other['improvement']='Changed review'
        self.comments[-1]['body']=scope['CRITIQUE_RESULT']+json.dumps(other)
        with self.assertRaises(ValueError):
            self.revision_exchange('send')
        self.assertEqual(self.posts,2)

    def test_revision_requires_approval_and_request(self):
        self.setup_revision()
        with self.assertRaises(ValueError):
            self.revision_exchange('send',False)
        with self.assertRaises(ValueError):
            self.revision_exchange('receive')
        self.assertEqual(self.posts,2)

    def test_revision_not_required_if_all_supported(self):
        saved,cr=self.setup_critique()
        obj=self.critique_response(cr)
        obj['assessments']=self.assessments()
        crit=scope['critique_evaluate'](json.dumps(obj),cr,saved)
        with self.assertRaises(ValueError):
            scope['revision_record'](self.record,saved,crit)

    def setup_reassess(self):
        saved,crit,rv=self.setup_revision()
        self.revision_exchange('send')
        self.revision_reply(self.revision_response(saved,crit,rv))
        self.revision_exchange('receive')
        rs=scope['revision_saved'](self.parent,rv,self.record,saved,crit)
        rr=scope['reassess_record'](self.record,saved,crit,rv,rs)
        return saved,crit,rv,rs,rr

    def reassess_exchange(self,action,approved=True):
        return scope['reassess_exchange'](self.parent,self.api,action,approved)

    def reassess_response(self,rr,status='supported'):
        obj=scope['reassess_template'](rr)
        obj['assessments']=self.assessments(status)
        obj['conclusion']='Bounded review, not research approval.'
        return obj

    def reassess_reply(self,obj,author='OWNER'):
        self.comments.append(dict(id=len(self.comments)+1,author_association=author,body=scope['REASSESS_RESULT']+json.dumps(obj)))

    def test_reassess_roundtrip_all_supported_still_locked(self):
        saved,crit,rv,rs,rr=self.setup_reassess()
        self.assertEqual(self.reassess_exchange('send')[0],'SENT')
        self.assertEqual(self.reassess_exchange('send')[0],'SENT')
        self.assertEqual(self.posts,4)
        self.assertEqual(self.reassess_exchange('receive')[0],'WAITING')
        self.reassess_reply(self.reassess_response(rr))
        self.assertEqual(self.reassess_exchange('receive')[0],'SAVED')
        result=scope['reassess_saved'](self.parent,rr,rs)
        self.assertEqual(result['state'],'READY_FOR_OWNER_CONSIDERATION')
        self.assertEqual(result['dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['research_access'],'LOCKED')
        self.assertEqual(result['holdout'],'LOCKED')
        self.assertEqual(result['further_revision'],'NOT_AUTHORIZED')
        self.assertEqual(scope['revision_saved'](self.parent,rv,self.record,saved,crit),rs)
        self.assertIn('独立性・内容は未検証',scope['reassess_display'](result))

    def test_reassess_failure_and_uncertainty_terminal(self):
        _,_,_,rs,rr=self.setup_reassess()
        for status,state in [('uncertain','FINAL_STOP_UNCERTAIN'),('failed','FINAL_STOP_FAILED')]:
            obj=self.reassess_response(rr)
            obj['assessments']['novelty']['status']=status
            result=scope['reassess_evaluate'](json.dumps(obj),rr,rs)
            self.assertEqual(result['state'],state)
            self.assertEqual(result['further_revision'],'NOT_AUTHORIZED')
        obj=self.reassess_response(rr,'uncertain')
        obj['assessments']['novelty']['status']='failed'
        self.assertEqual(scope['reassess_evaluate'](json.dumps(obj),rr,rs)['state'],'FINAL_STOP_FAILED')

    def test_reassess_terminal_saved_no_reissue(self):
        _,_,_,rs,rr=self.setup_reassess()
        self.reassess_exchange('send')
        self.reassess_reply(self.reassess_response(rr,'uncertain'))
        self.reassess_exchange('receive')
        self.assertEqual(scope['reassess_saved'](self.parent,rr,rs)['state'],'FINAL_STOP_UNCERTAIN')
        self.assertEqual(self.reassess_exchange('send')[0],'SAVED')
        self.assertEqual(self.revision_exchange('send')[0],'SAVED')
        self.assertEqual(self.posts,4)

    def test_reassess_identity_conclusion_and_axis_validation(self):
        _,_,_,rs,rr=self.setup_reassess()
        for key,val in [('request_id','0'*64),('revision_sha256','0'*64),('conclusion',''),('assessments',{})]:
            obj=self.reassess_response(rr)
            obj[key]=val
            with self.assertRaises(ValueError):
                scope['reassess_evaluate'](json.dumps(obj),rr,rs)

    def test_reassess_remote_revision_changed(self):
        saved,crit,rv,rs,rr=self.setup_reassess()
        obj=self.revision_response(saved,crit,rv)
        obj['proposal']['method']='Different bounded method.'
        self.comments[-1]['body']=scope['REVISION_RESULT']+json.dumps(obj)
        with self.assertRaises(ValueError):
            self.reassess_exchange('send')
        self.assertEqual(self.posts,3)

    def test_reassess_duplicate_and_untrusted(self):
        _,_,_,rs,rr=self.setup_reassess()
        self.reassess_exchange('send')
        self.reassess_reply(self.reassess_response(rr),'NONE')
        with self.assertRaises(ValueError):
            self.reassess_exchange('receive')
        self.comments.pop()
        self.reassess_reply(self.reassess_response(rr))
        self.reassess_reply(self.reassess_response(rr))
        with self.assertRaises(ValueError):
            self.reassess_exchange('receive')

    def test_reassess_requires_approval_and_prior_request(self):
        self.setup_reassess()
        with self.assertRaises(ValueError):
            self.reassess_exchange('send',False)
        with self.assertRaises(ValueError):
            self.reassess_exchange('receive')
        self.assertEqual(self.posts,3)

    def test_reassess_not_available_after_revision_stop(self):
        saved,crit,rv=self.setup_revision()
        self.revision_exchange('send')
        obj=self.revision_response(saved,crit,rv)
        obj['proposal']=scope['plan_template'](self.record)
        self.revision_reply(obj)
        self.revision_exchange('receive')
        with self.assertRaises(ValueError):
            self.reassess_exchange('send')
        self.assertEqual(self.posts,3)

    def setup_pilot_direct(self,kind='synthetic_method',status='supported'):
        self.exchange('send')
        obj=self.proposal()
        obj['kind']=kind
        obj['data_scope']='PRE2026_DESCRIPTIVE_ONLY' if kind=='descriptive_research' else 'NONE'
        self.reply(obj)
        self.exchange('receive')
        saved=scope['plan_saved'](self.parent,self.record)
        cr=scope['critique_record'](self.record,saved)
        self.critique_exchange('send')
        response=self.critique_response(cr)
        response['assessments']=self.assessments(status)
        self.critique_reply(response)
        self.critique_exchange('receive')
        return saved

    def pilot(self,approved=True):
        return scope['pilot_execute'](self.parent,self.api,approved)

    def test_pilot_real_fixed_comparison(self):
        self.assertEqual(scope['pilot_compare'](),{'separate_complete_bars':1,'separate_tail_minutes':5,'separate_volume':5,
            'joined_complete_bars':2,'joined_tail_minutes':0,'joined_volume':10,'joined_cross_boundary_bars':1})

    def test_pilot_direct_and_reuse(self):
        self.setup_pilot_direct()
        receipt=self.pilot()
        self.assertEqual(receipt['state'],'FIXED_FIXTURE_PASS')
        self.assertEqual(receipt['market_member_reads'],0)
        self.assertEqual(receipt['proposal_scientific_evaluation'],'NOT_PERFORMED')
        self.assertEqual(receipt['record']['research_access'],'LOCKED')
        self.assertEqual(receipt['record']['holdout'],'LOCKED')
        original=scope['pilot_compare']
        try:
            def fail():
                raise AssertionError('completed pilot must not rerun')
            scope['pilot_compare']=fail
            self.assertEqual(self.pilot(),receipt)
        finally:
            scope['pilot_compare']=original
        self.assertEqual(self.posts,2)

    def test_pilot_revised_path(self):
        _,_,_,_,rr=self.setup_reassess()
        self.reassess_exchange('send')
        self.reassess_reply(self.reassess_response(rr))
        self.reassess_exchange('receive')
        self.assertEqual(self.pilot()['state'],'FIXED_FIXTURE_PASS')
        self.assertEqual(self.posts,4)

    def test_pilot_approval_and_descriptive_rejected(self):
        self.setup_pilot_direct('descriptive_research')
        for approved in (False,True):
            with self.assertRaises(ValueError):
                self.pilot(approved)
        self.assertFalse((self.parent/scope['PLAN_PILOT_START']).exists())

    def test_pilot_failed_review_blocks(self):
        self.setup_pilot_direct(status='failed')
        with self.assertRaises((ValueError,FileNotFoundError)):
            self.pilot()
        self.assertFalse((self.parent/scope['PLAN_PILOT_START']).exists())

    def test_pilot_local_review_veto(self):
        saved=self.setup_pilot_direct()
        scope['plan_review_store'](self.parent,saved,self.assessments('uncertain'))
        with self.assertRaises(ValueError):
            self.pilot()
        self.assertFalse((self.parent/scope['PLAN_PILOT_START']).exists())

    def test_pilot_interrupted_claim_no_rerun(self):
        self.setup_pilot_direct()
        record=scope['pilot_context'](self.parent,self.record)[0]
        scope['followup_write_once'](self.parent/scope['PLAN_PILOT_START'],record)
        with self.assertRaises(ValueError):
            self.pilot()
        self.assertFalse((self.parent/scope['PLAN_PILOT_RESULT']).exists())

    def test_pilot_remote_review_changed(self):
        self.setup_pilot_direct()
        obj=json.loads(self.comments[-1]['body'][len(scope['CRITIQUE_RESULT']):])
        obj['improvement']='Changed remote review.'
        self.comments[-1]['body']=scope['CRITIQUE_RESULT']+json.dumps(obj)
        with self.assertRaises(ValueError):
            self.pilot()
        self.assertFalse((self.parent/scope['PLAN_PILOT_START']).exists())

    def test_pilot_final_uncertain_stops(self):
        _,_,_,_,rr=self.setup_reassess()
        self.reassess_exchange('send')
        self.reassess_reply(self.reassess_response(rr,'uncertain'))
        self.reassess_exchange('receive')
        with self.assertRaises(ValueError):
            self.pilot()
        self.assertFalse((self.parent/scope['PLAN_PILOT_START']).exists())

    def setup_pilot_analysis(self):
        self.setup_pilot_direct()
        self.pilot()
        _,_,rec=scope['pilot_analysis_context'](self.parent,self.record)
        return rec

    def analysis_exchange(self,action,approved=True):
        return scope['pilot_analysis_exchange'](self.parent,self.api,action,approved)

    def analysis_response(self,rec,propose=False):
        obj=scope['pilot_analysis_template'](rec)
        obj['interpretation']='The joined fixture creates one cross-session bar.'
        obj['limitations']='Fixed synthetic comparison only; the original proposal was not scientifically tested.'
        if propose:
            obj.update(decision='propose',next_question='How does missingness interact with session boundaries?',
                       next_method='Compare fixed artificial missing rows with a complete control.',
                       next_expected_evidence='Count invalid cross-boundary bars.',next_stop_condition='Stop after one comparison.',
                       budget_minutes=5,max_tests=1)
        return obj

    def analysis_reply(self,obj,author='OWNER'):
        self.comments.append(dict(id=len(self.comments)+1,author_association=author,body=scope['PILOT_ANALYSIS_RESULT']+json.dumps(obj)))

    def test_analysis_roundtrip_stop(self):
        rec=self.setup_pilot_analysis()
        self.assertEqual(self.analysis_exchange('send')[0],'SENT')
        self.assertEqual(self.analysis_exchange('send')[0],'SENT')
        self.assertEqual(self.posts,3)
        self.assertEqual(self.analysis_exchange('receive')[0],'WAITING')
        self.analysis_reply(self.analysis_response(rec))
        self.assertEqual(self.analysis_exchange('receive')[0],'SAVED')
        self.assertEqual(self.analysis_exchange('send')[0],'SAVED')
        result=scope['pilot_analysis_saved'](self.parent,rec)
        self.assertEqual(result['state'],'CYCLE_STOPPED')
        self.assertEqual(result['next_dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['holdout'],'LOCKED')

    def test_analysis_proposal_draft_only(self):
        rec=self.setup_pilot_analysis()
        self.analysis_exchange('send')
        self.analysis_reply(self.analysis_response(rec,True))
        self.analysis_exchange('receive')
        result=scope['pilot_analysis_saved'](self.parent,rec)
        self.assertEqual(result['state'],'NEXT_HYPOTHESIS_DRAFT_ONLY')
        self.assertEqual(result['research_access'],'LOCKED')
        self.assertEqual(result['next_dispatch'],'NOT_AUTHORIZED')
        self.assertIn('次の問い',scope['pilot_analysis_display'](result))
        self.assertEqual(self.posts,3)

    def test_analysis_exact_observation_identity_and_limits(self):
        rec=self.setup_pilot_analysis()
        for key,val in [('request_id','0'*64),('result_sha256','0'*64),('observed',{}),('limitations',''),
                        ('budget_minutes',31),('max_tests',4),('next_stop_condition','')]:
            obj=self.analysis_response(rec,True)
            obj[key]=val
            with self.assertRaises(ValueError):
                scope['pilot_analysis_evaluate'](json.dumps(obj),rec)
        obj=self.analysis_response(rec)
        obj['observed']=dict(obj['observed'],joined_cross_boundary_bars=True)
        with self.assertRaises(ValueError):
            scope['pilot_analysis_evaluate'](json.dumps(obj),rec)

    def test_analysis_public_payload_no_local_receipt(self):
        rec=self.setup_pilot_analysis()
        self.analysis_exchange('send')
        self.assertNotIn(rec['local_receipt_sha256'],self.comments[-1]['body'])
        self.assertNotIn('local_review_sha256',self.comments[-1]['body'])
        self.assertNotIn(str(self.parent),self.comments[-1]['body'])

    def test_analysis_requires_pilot_approval_and_request(self):
        self.setup_pilot_direct()
        with self.assertRaises(ValueError):
            self.analysis_exchange('send')
        self.pilot()
        for action,approved in [('send',False),('receive',True)]:
            with self.assertRaises(ValueError):
                self.analysis_exchange(action,approved)
        self.assertEqual(self.posts,2)

    def test_analysis_remote_duplicate_or_untrusted(self):
        rec=self.setup_pilot_analysis()
        self.analysis_exchange('send')
        self.analysis_reply(self.analysis_response(rec),'NONE')
        with self.assertRaises(ValueError):
            self.analysis_exchange('receive')
        self.comments.pop()
        self.analysis_reply(self.analysis_response(rec))
        self.analysis_reply(self.analysis_response(rec))
        with self.assertRaises(ValueError):
            self.analysis_exchange('receive')

    def test_analysis_changed_saved_remote_response_rejected(self):
        rec=self.setup_pilot_analysis()
        self.analysis_exchange('send')
        self.analysis_reply(self.analysis_response(rec))
        self.analysis_exchange('receive')
        obj=self.analysis_response(rec)
        obj['interpretation']='Changed after receipt'
        self.comments[-1]['body']=scope['PILOT_ANALYSIS_RESULT']+json.dumps(obj)
        with self.assertRaises(ValueError):
            self.analysis_exchange('receive')

    def test_analysis_revised_path(self):
        _,_,_,_,rr=self.setup_reassess()
        self.reassess_exchange('send')
        self.reassess_reply(self.reassess_response(rr))
        self.reassess_exchange('receive')
        self.pilot()
        _,_,rec=scope['pilot_analysis_context'](self.parent,self.record)
        self.analysis_exchange('send')
        self.analysis_reply(self.analysis_response(rec,True))
        self.analysis_exchange('receive')
        self.assertEqual(scope['pilot_analysis_saved'](self.parent,rec)['state'],'NEXT_HYPOTHESIS_DRAFT_ONLY')
        self.assertEqual(self.posts,5)


    def fresh_cycle_step(self,operation,action='receive',deny_compute=False):
        # Every operation imports the same production function definitions in
        # a NEW Python process. Only the mock mailbox and actual local JSON
        # receipts persist; no actual PC, GUI restart or live AI is claimed.
        worker=r"""
import json,runpy,sys
from pathlib import Path
module=runpy.run_path(sys.argv[1])
s=module['scope']
parent=Path(sys.argv[2])
payload=json.load(sys.stdin)
comments=payload['comments']
s['job_fetch']=lambda api:payload['live']
def api(endpoint,method='GET',body=None):
    if endpoint==s['MAIL_GET'] and method=='GET':
        return comments[:]
    if endpoint==s['MAIL_POST'] and method=='POST':
        comments.append(dict(id=len(comments)+1,body=body['body'],author_association='OWNER'))
        return comments[-1]
    raise AssertionError('unexpected endpoint')
def refuse_compute():
    raise AssertionError('completed or stopped pilot must not run')
if payload['deny_compute']:
    s['pilot_compare']=refuse_compute
try:
    fn=s[payload['operation']]
    if payload['operation']=='pilot_execute':
        result=fn(parent,api,approved=True)
    else:
        result=fn(parent,api,payload['action'],approved=True)
    out=dict(result=result,comments=comments,error=None)
except (ValueError,FileNotFoundError) as exc:
    out=dict(result=None,comments=comments,error=type(exc).__name__+':'+str(exc))
print(json.dumps(out,ensure_ascii=True))
"""
        before=sum(c['body'].startswith(('CTL_PLAN_REQUEST_V1\n','CTL_PLAN_CRITIQUE_REQUEST_V1\n','CTL_PLAN_REVISION_REQUEST_V1\n','CTL_PLAN_REASSESS_REQUEST_V1\n','CTL_PILOT_ANALYSIS_REQUEST_V1\n')) for c in self.comments)
        p=subprocess.run([sys.executable,'-I','-c',worker,str(Path(__file__).resolve()),str(self.parent)],
                         input=json.dumps(dict(comments=self.comments,live=self.live,operation=operation,action=action,deny_compute=deny_compute)),
                         text=True,encoding='utf-8',capture_output=True,timeout=20)
        self.assertEqual(p.returncode,0,p.stderr)
        out=json.loads(p.stdout)
        self.comments=out['comments']
        after=sum(c['body'].startswith(('CTL_PLAN_REQUEST_V1\n','CTL_PLAN_CRITIQUE_REQUEST_V1\n','CTL_PLAN_REVISION_REQUEST_V1\n','CTL_PLAN_REASSESS_REQUEST_V1\n','CTL_PILOT_ANALYSIS_REQUEST_V1\n')) for c in self.comments)
        self.posts+=after-before
        return out

    def fresh_success(self,operation,action='receive',deny_compute=False):
        out=self.fresh_cycle_step(operation,action,deny_compute)
        self.assertIsNone(out['error'])
        return out['result']

    def fresh_revised_cycle(self,status='supported'):
        self.assertEqual(self.fresh_success('plan_exchange','send')[0],'SENT')
        self.assertEqual(self.fresh_success('plan_exchange')[0],'WAITING')
        self.reply(self.proposal())
        self.assertEqual(self.fresh_success('plan_exchange')[0],'SAVED')
        saved=scope['plan_saved'](self.parent,self.record)
        self.assertEqual(self.fresh_success('critique_exchange','send')[0],'SENT')
        cr=scope['critique_record'](self.record,saved)
        self.critique_reply(self.critique_response(cr))
        self.assertEqual(self.fresh_success('critique_exchange')[0],'SAVED')
        crit=scope['critique_saved'](self.parent,cr,saved)
        rv=scope['revision_record'](self.record,saved,crit)
        self.assertEqual(self.fresh_success('revision_exchange','send')[0],'SENT')
        self.revision_reply(self.revision_response(saved,crit,rv))
        self.assertEqual(self.fresh_success('revision_exchange')[0],'SAVED')
        rs=scope['revision_saved'](self.parent,rv,self.record,saved,crit)
        rr=scope['reassess_record'](self.record,saved,crit,rv,rs)
        self.assertEqual(self.fresh_success('reassess_exchange','send')[0],'SENT')
        self.reassess_reply(self.reassess_response(rr,status))
        self.assertEqual(self.fresh_success('reassess_exchange')[0],'SAVED')
        return scope['reassess_saved'](self.parent,rr,rs)

    def test_cycle_fresh_processes_revised_full_path_and_reuse(self):
        final=self.fresh_revised_cycle()
        self.assertEqual(final['state'],'READY_FOR_OWNER_CONSIDERATION')
        receipt=self.fresh_success('pilot_execute')
        self.assertEqual(receipt['state'],'FIXED_FIXTURE_PASS')
        self.assertEqual(self.fresh_success('pilot_execute',deny_compute=True),receipt)
        _,_,rec=scope['pilot_analysis_context'](self.parent,self.record)
        self.assertEqual(self.fresh_success('pilot_analysis_exchange','send')[0],'SENT')
        self.assertEqual(self.fresh_success('pilot_analysis_exchange')[0],'WAITING')
        self.analysis_reply(self.analysis_response(rec,True))
        self.assertEqual(self.fresh_success('pilot_analysis_exchange')[0],'SAVED')
        result=scope['pilot_analysis_saved'](self.parent,rec)
        self.assertEqual(result['state'],'NEXT_HYPOTHESIS_DRAFT_ONLY')
        self.assertEqual(result['next_dispatch'],'NOT_AUTHORIZED')
        self.assertEqual(result['research_access'],'LOCKED')
        self.assertEqual(result['holdout'],'LOCKED')
        self.assertEqual(receipt['market_member_reads'],0)
        before={p.name:p.read_bytes() for p in self.parent.iterdir()}
        self.assertEqual(self.fresh_success('pilot_analysis_exchange','send')[0],'SAVED')
        self.assertEqual(self.fresh_success('pilot_execute',deny_compute=True),receipt)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.parent.iterdir()})
        self.assertEqual(self.posts,5)

    def test_cycle_fresh_processes_final_stop(self):
        final=self.fresh_revised_cycle('uncertain')
        self.assertEqual(final['state'],'FINAL_STOP_UNCERTAIN')
        before={p.name:p.read_bytes() for p in self.parent.iterdir()}
        for operation in ('pilot_execute','pilot_analysis_exchange'):
            out=self.fresh_cycle_step(operation,'send',deny_compute=True)
            self.assertIsNotNone(out['error'])
        self.assertEqual(self.fresh_success('revision_exchange','send')[0],'SAVED')
        self.assertEqual(self.fresh_success('reassess_exchange','send')[0],'SAVED')
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.parent.iterdir()})
        self.assertEqual(self.posts,4)

    def test_cycle_fresh_processes_interrupted_claim(self):
        self.fresh_revised_cycle()
        record=scope['pilot_context'](self.parent,self.record)[0]
        scope['followup_write_once'](self.parent/scope['PLAN_PILOT_START'],record)
        before={p.name:p.read_bytes() for p in self.parent.iterdir()}
        out=self.fresh_cycle_step('pilot_execute',deny_compute=True)
        self.assertEqual(out['error'],'ValueError:PILOT_ALREADY_STARTED_RECONCILE')
        self.assertFalse((self.parent/scope['PLAN_PILOT_RESULT']).exists())
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.parent.iterdir()})
        self.assertEqual(self.posts,4)

    def test_cycle_fresh_processes_remote_or_queue_drift(self):
        self.fresh_revised_cycle()
        before={p.name:p.read_bytes() for p in self.parent.iterdir()}
        self.live=dict(self.live,remote='OBSERVED_ACTIVE_STOP')
        self.assertIsNotNone(self.fresh_cycle_step('pilot_execute',deny_compute=True)['error'])
        self.live=dict(self.live,remote='OBSERVED_IDLE_NOT_ACQUIRED')
        obj=json.loads(self.comments[-1]['body'][len(scope['REASSESS_RESULT']):])
        obj['conclusion']='Changed after local receipt'
        self.comments[-1]['body']=scope['REASSESS_RESULT']+json.dumps(obj)
        self.assertIsNotNone(self.fresh_cycle_step('pilot_execute',deny_compute=True)['error'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.parent.iterdir()})
        self.assertEqual(self.posts,4)


    def remote_api(self,endpoint,method='GET',body=None):
        result=self.api(endpoint,method,body)
        if method=='POST':
            result['user']={'id':scope['REMOTE_OWNER_ID']}
        return result

    def remote_tick(self,approved=True,cancel=None):
        return scope['remote_tick'](self.parent,self.remote_api,cancel or threading.Event(),approved)

    def remote_setup(self):
        self.assertEqual(self.remote_tick()[0],'WAITING')
        rec=scope['resume_read'](self.parent/scope['REMOTE_READY_FILE'])
        return rec,scope['remote_command_template'](rec)

    def remote_reply(self,cmd,author='OWNER',uid=None):
        self.comments.append(dict(id=len(self.comments)+1,author_association=author,
            user={'id':scope['REMOTE_OWNER_ID'] if uid is None else uid},body=scope['REMOTE_COMMAND']+json.dumps(cmd)))

    def test_remote_roundtrip_and_no_repeat(self):
        rec,cmd=self.remote_setup()
        self.assertEqual(self.remote_tick()[0],'WAITING')
        self.remote_reply(cmd)
        self.assertEqual(self.remote_tick()[0],'SAVED')
        result=scope['resume_read'](self.parent/scope['REMOTE_RESULT_FILE'])
        self.assertEqual([result['observations'][k]['adjacent_pairs'] for k in ('complete','contiguous','dispersed')],[7,4,3])
        self.assertEqual(result['market_member_reads'],0)
        self.assertFalse(result['scientific_research_authorized'])
        self.assertEqual(self.posts,2)
        self.assertEqual(self.remote_tick()[0],'SAVED')
        self.assertEqual(self.posts,2)

    def test_remote_listen_auto_computes_and_posts(self):
        rec,cmd=self.remote_setup()
        self.remote_reply(cmd)
        self.assertEqual(scope['remote_listen'](self.parent,self.remote_api,threading.Event(),approved=True,max_polls=1)[0],'SAVED')
        self.assertEqual(self.posts,2)

    def test_remote_rejects_invalid_commands(self):
        rec,cmd=self.remote_setup()
        for change in (dict(operation='python'),dict(path='market.zip'),dict(missing_a=[0,1]),dict(missing_b=[True,4]),dict(missing_b=[3,4]),dict(session_id='0'*32)):
            self.remote_reply(dict(cmd,**change))
            with self.assertRaises(ValueError):
                self.remote_tick()
            self.comments.pop()
        self.assertFalse((self.parent/scope['REMOTE_CLAIM_FILE']).exists())

    def test_remote_owner_and_duplicate_rejected(self):
        rec,cmd=self.remote_setup()
        for author,uid in [('MEMBER',None),('OWNER',1)]:
            self.remote_reply(cmd,author,uid)
            with self.assertRaises(ValueError):
                self.remote_tick()
            self.comments.pop()
        self.remote_reply(cmd)
        self.remote_reply(cmd)
        with self.assertRaises(ValueError):
            self.remote_tick()
        self.assertFalse((self.parent/scope['REMOTE_CLAIM_FILE']).exists())

    def test_remote_stop_and_busy_and_approval(self):
        with self.assertRaises(ValueError):
            self.remote_tick(False)
        rec,cmd=self.remote_setup()
        self.remote_reply(cmd)
        cancel=threading.Event();cancel.set()
        self.assertEqual(self.remote_tick(cancel=cancel)[0],'STOPPED')
        self.live=dict(self.live,remote='OBSERVED_ACTIVE_STOP')
        with self.assertRaises(ValueError):
            self.remote_tick()
        self.assertFalse((self.parent/scope['REMOTE_CLAIM_FILE']).exists())

    def test_remote_interrupted_claim_stops(self):
        rec,cmd=self.remote_setup()
        self.remote_reply(cmd)
        scope['followup_write_once'](self.parent/scope['REMOTE_CLAIM_FILE'],{'schema':1,'comment_id':self.comments[-1]['id'],'command_sha256':scope['pilot_digest'](cmd)})
        with self.assertRaisesRegex(ValueError,'REMOTE_INTERRUPTED_RECONCILE'):
            self.remote_tick()
        self.assertFalse((self.parent/scope['REMOTE_RESULT_FILE']).exists())

    def test_remote_uncertain_post_no_retry(self):
        rec,cmd=self.remote_setup()
        self.remote_reply(cmd)
        def api(endpoint,method='GET',body=None):
            if method=='POST':
                raise OSError('network')
            return self.remote_api(endpoint,method,body)
        with self.assertRaises(OSError):
            scope['remote_tick'](self.parent,api,threading.Event(),True)
        self.assertTrue((self.parent/scope['REMOTE_RESULT_FILE']).exists())
        with self.assertRaisesRegex(ValueError,'REMOTE_POST_UNCERTAIN'):
            self.remote_tick()
        self.assertEqual(self.posts,1)

    def test_remote_orphan_refused(self):
        rec,cmd=self.remote_setup()
        (self.parent/scope['REMOTE_READY_FILE']).unlink()
        with self.assertRaisesRegex(ValueError,'REMOTE_ORPHAN'):
            self.remote_tick()
        self.assertEqual(self.posts,1)

    def test_remote_all_valid_masks(self):
        rec,cmd=self.remote_setup()
        for a in range(1,6):
            for b in range(1,6):
                for c in range(b+2,7):
                    obj=scope['remote_parse_command'](json.dumps(dict(cmd,missing_a=[a,a+1],missing_b=[b,c])),rec)
                    self.assertEqual(scope['remote_compute'](obj),scope['remote_expected'](obj))


    def seq_tick(self,approved=True,cancel=None):
        return scope['seq_tick'](self.parent,self.remote_api,cancel or threading.Event(),approved)

    def seq_setup(self):
        self.assertEqual(self.seq_tick()[:2],('WAITING',0))
        return scope['resume_read'](self.parent/scope['SEQ_FILE'])

    def seq_send(self,record,n,previous=None,op=None,parameters=None):
        cmd=scope['seq_template'](record,n,previous)
        if op is not None:
            cmd.update(operation=op,parameters=parameters)
        self.comments.append(dict(id=len(self.comments)+1,author_association='OWNER',user={'id':scope['REMOTE_OWNER_ID']},body=scope['SEQ_COMMAND']+json.dumps(cmd)))
        return cmd

    def test_sequence_four_jobs_and_reuse(self):
        rec=self.seq_setup()
        previous=None
        for n,op,p in [(1,None,None),(2,'session-boundary-v1',{}),(3,'horizon-completeness-v1',{'horizon':15,'missing':7}),(4,'horizon-completeness-v1',{'horizon':30,'missing':0})]:
            cmd=self.seq_send(rec,n,previous,op,p)
            self.assertEqual(self.seq_tick()[:2],('SAVED' if n==4 else 'WAITING',n))
            receipt=scope['resume_read'](self.parent/('remote_sequence_v2_%d_result.local.json'%n))
            self.assertEqual(receipt,scope['seq_receipt'](cmd))
            previous=scope['pilot_digest'](receipt)
        before={x.name:x.read_bytes() for x in self.parent.iterdir()}
        self.assertEqual(self.seq_tick()[:2],('SAVED',4))
        self.assertEqual(self.posts,5)
        self.assertEqual(before,{x.name:x.read_bytes() for x in self.parent.iterdir()})

    def test_sequence_rejects_skipped_or_premature_or_wrong_digest(self):
        rec=self.seq_setup()
        self.seq_send(rec,2)
        with self.assertRaises(ValueError):
            self.seq_tick()
        self.comments.pop()
        cmd=self.seq_send(rec,1)
        self.seq_send(rec,2,scope['pilot_digest'](scope['seq_receipt'](cmd)))
        with self.assertRaises(ValueError):
            self.seq_tick()
        self.comments.pop()
        self.assertEqual(self.seq_tick()[:2],('WAITING',1))
        self.seq_send(rec,2,'0'*64)
        with self.assertRaises(ValueError):
            self.seq_tick()
        self.assertFalse((self.parent/'remote_sequence_v2_2_claim.local.json').exists())

    def test_sequence_all_horizons_and_missing_positions(self):
        rec=self.seq_setup()
        for h in (1,5,15,30):
            for missing in range(30):
                cmd=scope['seq_template'](rec,1,None)
                cmd.update(operation='horizon-completeness-v1',parameters={'horizon':h,'missing':missing})
                cmd=scope['seq_parse'](json.dumps(cmd),rec,1,None)
                self.assertEqual(scope['seq_observations'](cmd,True),scope['seq_observations'](cmd))
        for op,p in [('exec',{}),('session-boundary-v1',{'path':'secret.zip'}),('horizon-completeness-v1',{'horizon':True,'missing':1}),('horizon-completeness-v1',{'horizon':5,'missing':30})]:
            cmd=scope['seq_template'](rec,1,None)
            cmd.update(operation=op,parameters=p)
            with self.assertRaises(ValueError):
                scope['seq_parse'](json.dumps(cmd),rec,1,None)

    def test_sequence_stop_and_restart_no_recompute(self):
        rec=self.seq_setup()
        cmd=self.seq_send(rec,1)
        cancel=threading.Event();cancel.set()
        self.assertEqual(self.seq_tick(cancel=cancel)[0],'STOPPED')
        self.assertFalse((self.parent/'remote_sequence_v2_1_claim.local.json').exists())
        self.assertEqual(self.seq_tick()[:2],('WAITING',1))
        previous=scope['pilot_digest'](scope['seq_receipt'](cmd))
        self.seq_send(rec,2,previous,'session-boundary-v1',{})
        self.assertEqual(self.seq_tick()[:2],('WAITING',2))
        self.assertEqual(self.posts,3)

    def test_sequence_uncertain_reply_and_history_mutation_stop(self):
        rec=self.seq_setup()
        cmd=self.seq_send(rec,1)
        def api(endpoint,method='GET',body=None):
            if method=='POST':
                self.remote_api(endpoint,method,body)
                raise OSError('lost response')
            return self.remote_api(endpoint,method,body)
        with self.assertRaises(OSError):
            scope['seq_tick'](self.parent,api,threading.Event(),True)
        self.assertEqual(self.seq_tick()[:2],('WAITING',1))
        self.assertEqual(self.posts,2)
        self.comments[-1]['body']+=' '
        with self.assertRaises(ValueError):
            self.seq_tick()

    def test_sequence_no_reply_after_uncertain_post_and_interruption(self):
        rec=self.seq_setup()
        cmd=self.seq_send(rec,1)
        scope['followup_write_once'](self.parent/'remote_sequence_v2_1_claim.local.json',{'schema':2,'comment_id':self.comments[-1]['id'],'command_sha256':scope['pilot_digest'](cmd)})
        with self.assertRaisesRegex(ValueError,'SEQ_INTERRUPTED_RECONCILE'):
            self.seq_tick()
        self.assertEqual(self.posts,1)

    def test_sequence_listener_no_confirmation_between_jobs(self):
        rec=self.seq_setup()
        cmd=self.seq_send(rec,1)
        class Cancel:
            def is_set(inner): return False
            def wait(inner,seconds):
                self.seq_send(rec,2,scope['pilot_digest'](scope['seq_receipt'](cmd)),'session-boundary-v1',{})
                return False
        progress=[]
        self.assertEqual(scope['seq_listen'](self.parent,self.remote_api,Cancel(),lambda n,m:progress.append((n,m)),True,max_polls=2)[0],'TIMEOUT')
        self.assertEqual(progress,[(1,4),(2,4)])
        self.assertEqual(self.posts,3)


    def service_tick(self,approved=True,cancel=None):
        return scope['seq_service_tick'](self.parent,self.remote_api,cancel or threading.Event(),approved)

    def service_batch(self,batch):
        path=scope['seq_batch_path'](self.parent,batch)
        self.assertEqual(self.service_tick()[:2],('WAITING',(batch-1)*4))
        rec=scope['resume_read'](path/scope['SEQ_FILE'])
        previous=None
        for n in range(1,5):
            cmd=self.seq_send(rec,n,previous,'horizon-completeness-v1',{'horizon':5,'missing':batch+n})
            result=self.service_tick()
            self.assertEqual(result[:2],('SAVED' if batch==3 and n==4 else 'WAITING',(batch-1)*4+n))
            previous=scope['pilot_digest'](scope['seq_receipt'](cmd))
        self.assertTrue((path/scope['SEQ_CLOSED']).exists())
        return rec

    def test_service_three_batches_and_immutable_completion(self):
        records=[self.service_batch(i) for i in range(1,4)]
        self.assertEqual(len({r['session_id'] for r in records}),3)
        self.assertEqual(self.posts,15)
        before={str(p.relative_to(self.parent)):p.read_bytes() for p in self.parent.rglob('*.json')}
        self.assertEqual(self.service_tick()[:2],('SAVED',12))
        self.assertEqual(self.posts,15)
        self.assertEqual(before,{str(p.relative_to(self.parent)):p.read_bytes() for p in self.parent.rglob('*.json')})

    def test_service_upgrades_existing_completed_v2_without_recompute(self):
        rec=self.seq_setup()
        previous=None
        for n in range(1,5):
            cmd=self.seq_send(rec,n,previous)
            self.assertEqual(self.seq_tick()[:2],('SAVED' if n==4 else 'WAITING',n))
            previous=scope['pilot_digest'](scope['seq_receipt'](cmd))
        self.assertEqual(self.service_tick()[:2],('WAITING',4))
        self.assertEqual(self.posts,5)
        self.assertEqual(self.service_tick()[:2],('WAITING',4))
        self.assertEqual(self.posts,6)
        second=scope['resume_read'](scope['seq_batch_path'](self.parent,2)/scope['SEQ_FILE'])
        self.assertNotEqual(second['session_id'],rec['session_id'])

    def test_service_archived_mutation_or_missing_stops(self):
        self.service_batch(1)
        original=self.comments[1]['body']
        self.comments[1]['body']+=' '
        with self.assertRaisesRegex(ValueError,'SEQ_BATCH_HISTORY_CHANGED'):
            self.service_tick()
        self.comments[1]['body']=original
        self.comments.pop(1)
        with self.assertRaisesRegex(ValueError,'SEQ_BATCH_HISTORY_MISSING'):
            self.service_tick()
        self.assertEqual(self.posts,5)

    def test_service_old_command_replay_stops_new_batch(self):
        first=self.service_batch(1)
        self.assertEqual(self.service_tick()[:2],('WAITING',4))
        self.seq_send(first,1)
        with self.assertRaises(ValueError):
            self.service_tick()
        second=scope['seq_batch_path'](self.parent,2)
        self.assertFalse((second/'remote_sequence_v2_1_claim.local.json').exists())

    def test_service_local_gap_and_capacity(self):
        scope['seq_batch_path'](self.parent,3).mkdir()
        with self.assertRaisesRegex(ValueError,'SEQ_BATCH_LOCAL_GAP'):
            self.service_tick()
        scope['seq_batch_path'](self.parent,3).rmdir()
        self.comments=[{'id':i+1,'body':'unrelated'} for i in range(91)]
        with self.assertRaisesRegex(ValueError,'SEQ_BATCH_MAIL_CAPACITY'):
            self.service_tick()
        self.assertEqual(self.posts,0)

    def test_service_cancel_and_resume_without_new_approval_per_batch(self):
        self.service_batch(1)
        cancel=threading.Event();cancel.set()
        self.assertEqual(self.service_tick(cancel=cancel)[0],'STOPPED')
        self.assertFalse(scope['seq_batch_path'](self.parent,2).exists())
        progress=[]
        self.assertEqual(scope['seq_service_listen'](self.parent,self.remote_api,threading.Event(),lambda n,m:progress.append((n,m)),True,max_polls=1)[0],'TIMEOUT')
        self.assertEqual(progress,[(4,12)])
        self.assertEqual(self.posts,6)


    def test_stats_pattern_reference_all_horizons(self):
        for length in (2,8,30,31,60):
            for h in (1,5,15,30):
                for pattern in ('flat','alternating','step'):
                    for missing in ([],[0],list(range(min(8,length)))):
                        p=dict(length=length,horizon=h,pattern=pattern,missing=missing)
                        self.assertEqual(scope['seq_stats_observations'](p,True),scope['seq_stats_observations'](p))
        p=dict(length=4,horizon=1,pattern='alternating',missing=[])
        r=scope['seq_stats_observations'](p,True)
        self.assertEqual((r['positive'],r['negative'],r['zero']),(2,1,0))
        self.assertEqual(r['mean_return_ratio'],[3,6])
        self.assertEqual(r['sample_return_variance_ratio'],[18,24])

    def test_stats_parameter_refusal(self):
        p=dict(length=30,horizon=5,pattern='step',missing=[1])
        for bad in (dict(length=True),dict(length=61),dict(horizon=3),dict(pattern='file'),dict(missing=[2,1]),dict(missing=[1,1]),dict(missing=[True]),dict(missing=[30]),dict(missing=list(range(9))),dict(path='local.zip')):
            with self.assertRaises(ValueError):
                scope['seq_stats_validate'](dict(p,**bad))

    def test_stats_remote_roundtrip(self):
        rec=self.seq_setup()
        cmd=self.seq_send(rec,1,None,'descriptive-pattern-v1',dict(length=8,horizon=1,pattern='alternating',missing=[2,3]))
        self.assertEqual(self.seq_tick()[:2],('WAITING',1))
        result=scope['resume_read'](self.parent/'remote_sequence_v2_1_result.local.json')
        self.assertEqual(result,scope['seq_receipt'](cmd))
        self.assertEqual(result['observations']['observed_pairs'],4)
        self.assertEqual(self.posts,2)

    def test_stats_legacy_session_unchanged(self):
        rec=scope['seq_record'](self.live,'a'*32,scope['SEQ_OPS_LEGACY'])
        scope['followup_write_once'](self.parent/scope['SEQ_FILE'],rec)
        self.assertNotIn('descriptive-pattern-v1',scope['seq_ready_body'](rec))
        self.assertEqual(self.seq_tick()[:2],('WAITING',0))
        cmd=self.seq_send(rec,1,None,'descriptive-pattern-v1',dict(length=8,horizon=1,pattern='flat',missing=[]))
        with self.assertRaises(ValueError):
            self.seq_tick()
        self.comments.pop()
        self.seq_send(rec,1,None,'session-boundary-v1',{})
        self.assertEqual(self.seq_tick()[:2],('WAITING',1))


    def test_auto_remote_grant_expiry_and_revoke(self):
        now=1000
        self.assertIsNone(scope['auto_remote_read'](self.parent,now))
        with self.assertRaises(ValueError):
            scope['auto_remote_enable'](self.parent,now)
        grant=scope['auto_remote_enable'](self.parent,now,True)
        self.assertEqual(scope['auto_remote_read'](self.parent,now+1),grant)
        self.assertIsNone(scope['auto_remote_read'](self.parent,now-1))
        self.assertIsNone(scope['auto_remote_read'](self.parent,now+86400))
        scope['auto_remote_disable'](self.parent)
        self.assertIsNone(scope['auto_remote_read'](self.parent,now+2))

    def test_auto_remote_no_network_without_grant(self):
        now=lambda:1000
        grant=scope['auto_remote_enable'](self.parent,now(),True)
        scope['auto_remote_disable'](self.parent)
        self.assertEqual(scope['auto_remote_tick'](self.parent,self.remote_api,threading.Event(),grant,now)[0],'STOPPED')
        self.assertEqual(self.posts,0)

    def test_auto_remote_reuses_grant_and_ready(self):
        now=lambda:1000
        grant=scope['auto_remote_enable'](self.parent,now(),True)
        self.assertEqual(scope['auto_remote_tick'](self.parent,self.remote_api,threading.Event(),grant,now)[:2],('WAITING',0))
        rec=scope['resume_read'](self.parent/scope['SEQ_FILE'])
        cmd=self.seq_send(rec,1)
        self.assertEqual(scope['auto_remote_tick'](self.parent,self.remote_api,threading.Event(),grant,now)[:2],('WAITING',1))
        before=self.posts
        self.assertEqual(scope['auto_remote_tick'](self.parent,self.remote_api,threading.Event(),grant,now)[:2],('WAITING',1))
        self.assertEqual(self.posts,before)

    def test_auto_remote_expired_or_changed_scope(self):
        now=lambda:1000
        grant=scope['auto_remote_enable'](self.parent,now(),True)
        self.assertEqual(scope['auto_remote_tick'](self.parent,self.remote_api,threading.Event(),grant,lambda:87400)[0],'STOPPED')
        bad=dict(grant,max_total_commands=13)
        scope['auto_remote_save'](self.parent,bad)
        with self.assertRaises(ValueError):
            scope['auto_remote_read'](self.parent,now())
        self.assertEqual(self.posts,0)

    def test_auto_remote_guard_rechecks_before_api(self):
        now=lambda:1000
        grant=scope['auto_remote_enable'](self.parent,now(),True)
        original=scope['seq_service_tick']
        def service(parent,api,gate,approved=False):
            self.assertTrue(approved)
            self.assertFalse(gate.is_set())
            scope['auto_remote_disable'](parent)
            self.assertTrue(gate.is_set())
            return api(scope['MAIL_GET'])
        scope['seq_service_tick']=service
        try:
            with self.assertRaisesRegex(ValueError,'AUTO_REMOTE_STOP'):
                scope['auto_remote_tick'](self.parent,self.remote_api,threading.Event(),grant,now)
        finally:
            scope['seq_service_tick']=original
        self.assertEqual(self.posts,0)
