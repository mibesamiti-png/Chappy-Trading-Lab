"""Synthetic journal acceptance, without transport or market access."""
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
import runner_hlt_journal as journal
from runner_hlt_wire import digest


class HltJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.pair='a'*32
        self.session='b'*32
        self.req=dict(v=1,kind='request',pairing_id=self.pair,
                      session_id=self.session,request_id='c'*32,
                      issued=100,op='tick',seq=1,body={'response':None})
        self.allow=lambda:True
        journal.provision(self.root,self.pair,self.session,2)

    def claim(self,req=None,now=100,authorized=None):
        return journal.claim(self.root,req or self.req,now=now,
                             authorized=authorized or self.allow)

    def status(self):
        return journal.status(self.root,self.pair,self.session)

    def read(self,can_read=None):
        return journal.receipt(self.root,self.pair,self.session,1,digest(self.req),
                               can_read=can_read or self.allow)

    def test_saved_result_recovered_without_mutation_or_replay(self):
        self.assertEqual(self.claim(),digest(self.req))
        result=dict(state='NEED_DECISION',request={'context':{'synthetic':'x'*9000}})
        journal.save_receipt(self.root,self.req,result)
        before=(self.root/journal.NAME).read_bytes()
        self.assertEqual(self.read()['result'],result)
        self.assertNotIn('result',self.read(lambda:False))
        self.assertEqual(self.status()['next_seq'],2)
        self.assertEqual(before,(self.root/journal.NAME).read_bytes())
        with self.assertRaisesRegex(ValueError,'HLT_RECEIPT_ONLY'):
            self.claim()
        with self.assertRaisesRegex(ValueError,'HLT_SEQUENCE_CONFLICT'):
            self.claim(dict(self.req,request_id='d'*32))
        with self.assertRaisesRegex(ValueError,'HLT_RECEIPT_ALREADY_SAVED'):
            journal.save_receipt(self.root,self.req,result)

    def test_pending_claim_survives_failed_save_and_reopen(self):
        self.claim()
        with self.assertRaisesRegex(ValueError,'HLT_RECEIPT_SIZE'):
            journal.save_receipt(self.root,self.req,{'oversize':'x'*65536})
        self.assertTrue(self.status()['pending_claim'])
        self.assertEqual(self.read()['state'],'NEEDS_REVIEW')
        with self.assertRaisesRegex(ValueError,'HLT_NEEDS_REVIEW'):
            self.claim(dict(self.req,seq=2,request_id='d'*32))
        with self.assertRaises(FileExistsError):
            journal.provision(self.root,self.pair,self.session,2)

    def test_sequence_limit_clock_authority_and_missing_journal(self):
        with self.assertRaisesRegex(ValueError,'HLT_JOURNAL_AUTHORITY'):
            self.claim(authorized=lambda:False)
        with self.assertRaisesRegex(ValueError,'HLT_SEQUENCE_LIMIT'):
            self.claim(dict(self.req,seq=2))
        self.claim()
        journal.save_receipt(self.root,self.req,{'state':'SAVED'})
        req2=dict(self.req,seq=2,request_id='d'*32)
        with self.assertRaisesRegex(ValueError,'HLT_CLOCK_ROLLBACK'):
            self.claim(req2,now=99)
        with self.assertRaisesRegex(ValueError,'HLT_REQUEST_REPLAY'):
            self.claim(dict(req2,request_id=self.req['request_id']))
        self.claim(req2)
        journal.save_receipt(self.root,req2,{'state':'COMPLETE'})
        with self.assertRaisesRegex(ValueError,'HLT_SEQUENCE_LIMIT'):
            self.claim(dict(req2,seq=3,request_id='e'*32))
        empty=self.root/'empty';empty.mkdir()
        with self.assertRaises(FileNotFoundError):
            journal.status(empty,self.pair,self.session)
        self.assertEqual(list(empty.iterdir()),[])

    def test_concurrent_claim_at_most_one_commits(self):
        def attempt(_):
            try:
                self.claim()
                return 'claimed'
            except ValueError:
                return 'refused'
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(attempt,range(2))),['claimed','refused'])
        self.assertTrue(self.status()['pending_claim'])


    def test_request_replay_persists_across_reopen_and_clock_rollback(self):
        status=dict(self.req,op='status',seq=None,body={})
        self.assertTrue(journal.accept_fresh(self.root,status,now=100))
        self.assertFalse(journal.accept_fresh(self.root,status,now=100))
        # Each call opens a fresh SQLite connection; no in-memory replay cache.
        self.assertFalse(journal.accept_fresh(self.root,
                         dict(status,issued=101),now=101))
        self.assertFalse(journal.accept_fresh(self.root,
                         dict(status,request_id='d'*32),now=99))
        self.assertTrue(journal.accept_fresh(self.root,
                        dict(status,op='stop',request_id='d'*32),now=99))
        self.assertFalse(journal.accept_fresh(self.root,
                         dict(status,op='stop',request_id='d'*32),now=100))
        self.assertEqual(self.status()['next_seq'],1)

    def test_concurrent_request_id_reserved_once(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda _:journal.accept_fresh(
                self.root,self.req,now=100),range(2)))
        self.assertCountEqual(outcomes,[True,False])
        self.assertEqual(self.status()['next_seq'],1)
