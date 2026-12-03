"""Real Tk geometry checks with a minimal synthetic base desktop, no market inputs."""
import ast
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import unittest

SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='install_runner_controls')
scope={'ttk':ttk}
exec(compile(ast.Module(body=[node],type_ignores=[]),str(SOURCE),'exec'),scope)

class LayoutTests(unittest.TestCase):
    def check_layout(self,manager):
        root=tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry('640x480')
        toolbar=ttk.Frame(root)
        log=tk.Text(root,height=12)
        if manager=='pack':
            toolbar.pack(fill='x')
            log.pack(fill='both',expand=True)
        else:
            toolbar.grid(row=0,column=0,sticky='ew')
            log.grid(row=1,column=0,sticky='nsew')
            root.columnconfigure(0,weight=1)
            root.rowconfigure(1,weight=1)
        class Owner:
            pass
        owner=Owner()
        owner.root=root
        calls=[]
        methods=('configure_folders','run_research_probe','run_ohlcv_probe','configure_parquet',
                 'run_market_catalog','open_market_selection','run_synthetic_research','run_footer_probe','toggle_remote_auto','run_batch_adapter_probe','run_control_plane','open_job_manager','run_dual_guard','open_diagnostics','hlt_settings','prepare_migration_backup','manage_research_store')
        for name in methods:
            setattr(owner,name,lambda n=name:calls.append(n))
        scope['install_runner_controls'](owner)
        names=('folder_btn','probe_btn','ohlcv_btn','parquet_btn','catalog_btn','selection_btn','synthetic_run_btn','footer_probe_btn','auto_remote_btn','batch_adapter_btn','control_plane_btn','job_manager_btn','dual_guard_btn','diag_btn','hlt_btn','migration_btn','research_store_btn')
        main_names=('folder_btn','catalog_btn','selection_btn','job_manager_btn','control_plane_btn','migration_btn','research_store_btn')
        check_names=('probe_btn','ohlcv_btn','parquet_btn','synthetic_run_btn','footer_probe_btn','batch_adapter_btn','dual_guard_btn','diag_btn')
        common=('auto_remote_btn','hlt_btn','hlt_status_label','research_lock_label')
        self.assertEqual(owner.runner_tabs.select(),str(owner.runner_main_tab))
        self.assertIn('ロック中',owner.research_lock_label.cget('text'))
        for geometry in ('640x480','1000x600','640x480'):
            root.geometry(geometry)
            root.update()
            bottom=root.winfo_rooty()+root.winfo_height()
            right=root.winfo_rootx()+root.winfo_width()
            owner.hlt_status_label.configure(text='Hub連携: 記録要確認 / 自動再実行なし / 権限終了 / 状態変更枠 40/40 / 人工サイクル 2/2')
            for status in ('自動待受 12/12','自動待受 異常停止','自動待受 認証待ち'):
                owner.auto_remote_btn.configure(text=status)
                for tab,visible,hidden in ((owner.runner_main_tab,main_names,check_names),
                                           (owner.runner_check_tab,check_names,main_names)):
                    owner.runner_tabs.select(tab)
                    root.update_idletasks()
                    for name in visible+common:
                        widget=getattr(owner,name)
                        self.assertTrue(widget.winfo_ismapped(),name)
                        self.assertGreaterEqual(widget.winfo_rootx(),root.winfo_rootx(),name)
                        self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),right,name)
                        self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),bottom,name)
                    for name in hidden:
                        self.assertFalse(getattr(owner,name).winfo_ismapped(),name)
                    self.assertGreaterEqual(owner.runner_footer.winfo_rooty(),log.winfo_rooty()+log.winfo_height())
        self.assertEqual(calls,[])  # Navigation never invokes a command.
        for name in names:
            if name in main_names:
                owner.runner_tabs.select(owner.runner_main_tab)
            elif name in check_names:
                owner.runner_tabs.select(owner.runner_check_tab)
            root.update_idletasks()
            getattr(owner,name).invoke()
        self.assertEqual(calls,list(methods))
        owner.diag_btn.configure(state='disabled')
        owner.diag_btn.invoke()
        self.assertEqual(calls,list(methods))
    def test_packed_desktop(self):
        self.check_layout('pack')
    def test_gridded_desktop(self):
        self.check_layout('grid')
    def test_packaged_qa_connection_diagnostics_and_geometry(self):
        import subprocess,sys
        code=r'''import sys,tempfile,tkinter as tk
from pathlib import Path
from importlib.machinery import SourceFileLoader
from unittest.mock import patch
source=Path(sys.argv[1])
sys.path.insert(0,str(source.parent))
module=SourceFileLoader("qa_layout_fixture",str(source)).load_module()
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp).resolve()
    root=tk.Tk()
    try:
        app=module.DataDesktop(root,base/'existing.sqlite')
        for callback in root.tk.splitlist(root.tk.call('after','info')):
            root.after_cancel(callback)
        logs=[]
        with patch.object(app,'log',side_effect=logs.append):
            app.busy=True
            app.hlt_ready_btn.invoke()
            assert '[BUSY]' in logs[-1],logs
            app.hlt_settings()
            assert '[BUSY]' in logs[-1],logs
            app.busy=False
            app.saved_token=''
            app.hlt_settings()
            assert '[AUTH]' in logs[-1],logs
            app.hlt_copy_pairing_path()
            assert '[PATH]' in logs[-1],logs
            app.saved_token='artificial-saved-auth'
            app.token.set(app.saved_token)
            with patch.object(module,'job_fetch',side_effect=AssertionError('unexpected fetch')) as fetch:
                app.hlt_ready_btn.invoke()
                assert '[LOCAL_READY]' in logs[-1],logs
                def changed(*a,**k):
                    app.busy=True
                    return True
                # The version selector now precedes v1 consent. Exercise
                # cancellation and stale context at that actual modal boundary.
                with patch.object(module.messagebox,'askyesnocancel',return_value=None) as choose, \
                     patch.object(module.messagebox,'askyesno',side_effect=AssertionError('unexpected execution approval')):
                    app.hlt_settings()
                    choose.assert_called_once()
                assert not app.hlt_setup_prompt
                with patch.object(module.messagebox,'askyesnocancel',side_effect=changed) as choose, \
                     patch.object(module.messagebox,'askyesno',side_effect=AssertionError('unexpected execution approval')):
                    app.hlt_settings()
                    choose.assert_called_once()
                assert '[CHANGED]' in logs[-1],logs
                assert not app.hlt_setup_prompt
                app.busy=False
                assert not app.hlt_v2_selected
                assert not (base/'hlt_v2').exists()
                fetch.assert_not_called()
            assert not (base/'hlt_setup_claim.local.json').exists()
            app.hlt_diagnostic('secret-canary-raw-error')
            assert '[UNKNOWN]' in logs[-1] and 'secret-canary' not in logs[-1]
        assert not (base/'hlt_setup_claim.local.json').exists()
        # Fixed artificial selection without new consent, network or writes.
        hlt=app.hlt_modules['runner_hlt_desktop']
        with patch.object(hlt,'evidence_roots',return_value=[base]), \
             patch.object(hlt,'capture_final_evidence',return_value=('MISSING',None)) as capture:
            dialog=app.hlt_evidence_window()
            assert dialog is not None
            dialog.update_idletasks()
            assert capture.call_args.kwargs['read_only'] is True
            assert capture.call_count==1
            dialog.destroy()
        app.hlt_status_label.configure(text='Hub連携: '+('研究DB保存要確認 / 権限終了 / 状態変更枠 40/40 / '*3))
        for size in ('850x650','1000x700'):
            root.geometry(size)
            root.update()
            for tab in (app.runner_main_tab,app.runner_check_tab):
                app.runner_tabs.select(tab);root.update_idletasks()
                for widget in (app.hlt_btn,app.hlt_path_btn,app.hlt_ready_btn,app.hlt_evidence_btn,app.auto_remote_btn,app.research_lock_label,app.hlt_status_label,app.runner_tabs):
                    assert widget.winfo_ismapped(),str(widget)
                    assert widget.winfo_rootx()+widget.winfo_width()<=root.winfo_rootx()+root.winfo_width(),str(widget)
                    assert widget.winfo_rooty()+widget.winfo_height()<=root.winfo_rooty()+root.winfo_height(),str(widget)
    finally:
        root.destroy()
print("QA_LAYOUT_PASS")
'''
        result=subprocess.run([sys.executable,'-c',code,str(SOURCE)],
            capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('QA_LAYOUT_PASS',result.stdout)

    def test_packaged_desktop_initializes_without_missing_imports(self):
        import subprocess,sys
        code='''import sys,tempfile,tkinter as tk
from pathlib import Path
from importlib.machinery import SourceFileLoader
sys.path.insert(0,str(Path(sys.argv[1]).parent))
module=SourceFileLoader("packaged_fixture",sys.argv[1]).load_module()
with tempfile.TemporaryDirectory() as tmp:
    root=tk.Tk()
    root.withdraw()
    app=module.DataDesktop(root,Path(tmp)/"existing.sqlite")
    root.update_idletasks()
    assert app.hlt_link is not None
    assert app.hlt_modules["runner_hlt_desktop"]
    assert app.hlt_modules["runner_migration_preflight"].stage_backup_pair
    assert not app.hlt_link.blocks_update()
    root.destroy()
print("HLT_DESKTOP_START_PASS")
'''
        result=subprocess.run([sys.executable,'-c',code,str(SOURCE)],
            capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('HLT_DESKTOP_START_PASS',result.stdout)

    def test_packaged_v2_canceled_setup_fresh_trial_and_restart(self):
        import subprocess,sys
        code=r'''import sys,tempfile,os,tkinter as tk
from pathlib import Path
from importlib.machinery import SourceFileLoader
from unittest.mock import patch
sys.path.insert(0,str(Path(sys.argv[1]).parent))
module=SourceFileLoader("packaged_v2_fresh",sys.argv[1]).load_module()
# Windows exercises real DPAPI; Linux uses an artificial identity codec only.
def fixture_crypto(data,protect):
    return data
real_modules=module.continuation_modules
def load_modules(*,include_v2=False):
    mods=real_modules(include_v2=include_v2)
    if include_v2 and os.name!='nt':
        desk=mods['runner_hlt_v2_desktop']
        prepare=desk.prepare_setup
        bind=desk.DesktopBinding
        capture=mods['runner_hlt_v2_evidence'].capture
        def setup(*a,**kw):
            kw.setdefault('crypto',fixture_crypto)
            return prepare(*a,**kw)
        def binding(*a,**kw):
            kw.setdefault('crypto',fixture_crypto)
            return bind(*a,**kw)
        def evidence(*a,**kw):
            kw.setdefault('crypto',fixture_crypto)
            return capture(*a,**kw)
        desk.prepare_setup=setup
        desk.DesktopBinding=binding
        mods['runner_hlt_v2_evidence'].capture=evidence
    return mods
module.continuation_modules=load_modules

def snapshot(root):
    return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
def launch(base):
    root=tk.Tk();root.withdraw()
    app=module.DataDesktop(root,base/'jobs.sqlite3')
    for cb in root.tk.splitlist(root.tk.call('after','info')):
        root.after_cancel(cb)
    return root,app

with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp).resolve()
    root,app=launch(base)
    token='artificial-v2-setup'
    app.saved_token=token;app.token.set(token)
    with patch.object(module.messagebox,'askyesnocancel',return_value=True) as ask:
        app.hlt_settings()
        assert ask.call_args.args[0]=='Hub通信方式'
    assert app.hlt_v2_selected
    desk=app.hlt_modules['runner_hlt_v2_desktop']
    pairing=app.hlt_modules['runner_hlt_v2_pairing']
    kwargs={} if os.name=='nt' else {'crypto':fixture_crypto}
    first=app.hlt_link.root
    original=pairing.load(first,**kwargs)
    assert first==base/'hlt_v2' and not app.hlt_link.blocks_update()
    with patch.object(module.messagebox,'askyesno',return_value=True) as ask:
        app.hlt_settings()
        assert ask.call_args.args[0]=='Hub v2 保存済み許可の取消'
    assert (first/desk.SETUP_STOP).exists()
    before=snapshot(first)
    with patch.object(module.messagebox,'askyesno',return_value=False) as ask:
        app.hlt_settings()
        assert ask.call_args.args[0]=='Hub v2 新規接続試行'
    assert app.hlt_link.root==first and snapshot(first)==before
    assert not (base/'hlt_v2_trials').exists()
    with patch.object(module.messagebox,'askyesno',return_value=True) as ask:
        app.hlt_settings()
        assert ask.call_args.args[0]=='Hub v2 新規接続試行'
    second=app.hlt_link.root
    assert second==base/'hlt_v2_trials'/'trial-01',app.hlt_link.status
    new=pairing.load(second,**kwargs)
    assert all(new[k]!=original[k] for k in ('pairing_id','session_id','key_hex'))
    assert not (second/desk.EXECUTION_CONSENT).exists()
    assert not (second/desk.cycles.SESSION).exists()
    assert not app.hlt_link.blocks_update()
    assert snapshot(first)==before
    assert app.hlt_evidence_sources()==(('v2',first),('v2',second))
    assert app.hlt_evidence_read(('v2',first))==('NOT_FINAL',None)
    app.hlt_copy_pairing_path()
    assert root.clipboard_get()==str(second/pairing.NAME)
    root.destroy()
    root,app=launch(base)
    assert app.hlt_v2_selected and app.hlt_link.root==second
    assert app.hlt_evidence_sources()==(('v2',first),('v2',second))
    assert snapshot(first)==before and not app.hlt_link.blocks_update()
    assert not (second/desk.EXECUTION_CONSENT).exists()
    root.destroy()
print('V2_GUI_FRESH_TRIAL_PASS')
'''
        result=subprocess.run([sys.executable,'-c',code,str(SOURCE)],
            capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('V2_GUI_FRESH_TRIAL_PASS',result.stdout)

    def test_packaged_hlt_update_and_close_boundary(self):
        import subprocess,sys
        code=r'''import sys,tempfile,tkinter as tk,threading,time,json
from pathlib import Path
from importlib.machinery import SourceFileLoader
sys.path[:0]=[str(Path(sys.argv[1]).parent),str(Path(sys.argv[1]).parents[2]/'tests')]
module=SourceFileLoader("packaged_boundary_fixture",sys.argv[1]).load_module()
import test_runner_zip_synthetic_cycles as fixture

class TokenVault:
    def load(self):return 'artificial-saved-auth'
class PairVault:
    def __init__(self,path):self.path=path
    def save(self,raw):self.path.write_text(raw,encoding='utf-8')
    def load(self):return self.path.read_text(encoding='utf-8')

f=fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
f.setUp()
try:
    for mode in ('update','close','revoke'):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            session=base/'launcher';session.mkdir()
            root=tk.Tk();root.withdraw()
            app=module.DataDesktop(root,base/'existing.sqlite',session=session,vault=TokenVault())
            # No background diagnostics, updater probes or GitHub operations.
            # Explicitly drive the existing Tk callbacks in this fixture.
            for callback in root.tk.splitlist(root.tk.call('after','info')):
                root.after_cancel(callback)
            hlt=app.hlt_modules['runner_hlt_desktop']
            import socket
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            runtime=dict(f.s,VERSION=module.VERSION)
            hlt.provision(base,runtime,f.session['queue_record'],app.saved_token,now=100,
                          approved=True,port=port,vault_factory=PairVault)
            link=hlt.DesktopLink(app,runtime,vault_factory=PairVault,now=lambda:101)
            app.hlt_link=link;app.hlt_poll()
            assert link.blocks_update() and not link.blocked,link.status
            assert app.hlt_status_label.cget('text')=='Hub連携: '+link.status
            saved=(base/'synthetic_cycle_session.local.json').read_bytes()
            (session/'update.json').write_text('{}',encoding='utf-8')
            assert not app.update_tick()
            assert not (session/'resume.json').exists()
            if mode=='close':
                app.close();app.close()
                assert app.closing and link.cancel.is_set()
                assert not app.update_tick()
                app.hlt_settings()  # Closing guard must prevent any new setup dialog.
            else:
                link.shutdown()
            deadline=time.monotonic()+8
            while link.blocks_update() and time.monotonic()<deadline:
                time.sleep(.02);link.poll()
            assert not link.blocks_update()
            assert (base/'synthetic_cycle_session.local.json').read_bytes()==saved
            assert not (base/'synthetic_cycle_revoked.local.json').exists()
            if mode=='update':
                assert app.update_tick()
                assert app.exit_code==75 and app.update_exiting
                data=json.loads((session/'resume.json').read_text())
                assert data==dict(resident=False,post=False,interval='60',update=True)
            elif mode=='close':
                assert app.closing and not app.busy
                app.drain()
                assert app.exit_code==0 and not (session/'resume.json').exists()
            else:
                # Use the actual GUI callback, not just the adapter helper.
                original_vault=hlt.PairingVault
                original_ask=module.messagebox.askyesno
                calls=[]
                try:
                    hlt.PairingVault=PairVault
                    module.messagebox.askyesno=lambda *a,**k: calls.append(a[0]) or False
                    app.hlt_settings()
                    assert not (base/'synthetic_cycle_revoked.local.json').exists()
                    module.messagebox.askyesno=lambda *a,**k: calls.append(a[0]) or True
                    app.hlt_settings()
                    assert calls==['保存済みHub連携許可の取消']*2,calls
                    assert hlt.previous_closed(base,PairVault)
                    assert (base/'synthetic_cycle_session.local.json').read_bytes()==saved
                    assert not (base/hlt.TRIALS).exists()
                    app.hlt_poll()
                    assert '取消済み' in app.hlt_status_label.cget('text')
                finally:
                    hlt.PairingVault=original_vault
                    module.messagebox.askyesno=original_ask
                    root.destroy()
    print('HLT_BOUNDARY_PASS')
finally:
    f.doCleanups()
'''
        result=subprocess.run([sys.executable,'-c',code,str(SOURCE)],
            capture_output=True,text=True,timeout=40)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('HLT_BOUNDARY_PASS',result.stdout)


    def test_packaged_migration_button_prepares_only_inert_backup(self):
        import subprocess,sys
        code=r'''import sys,tempfile,tkinter as tk,time,zipfile
from pathlib import Path
from importlib.machinery import SourceFileLoader
from unittest.mock import patch
source=Path(sys.argv[1])
sys.path[:0]=[str(source.parent),str(source.parents[2]/'tests')]
module=SourceFileLoader("packaged_migration_fixture",str(source)).load_module()
import test_runner_migration_preflight as fixture
f=fixture.PreflightTests('test_bundle_preserves_registered_bytes_without_activation')
f.setUp()
try:
    outputs,data=f.output_pair()
    before=(f.path.read_bytes(),outputs.read_bytes(),f.raw)
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        root=tk.Tk();root.withdraw()
        try:
            app=module.DataDesktop(root,base/'existing.sqlite')
            for callback in root.tk.splitlist(root.tk.call('after','info')):
                root.after_cancel(callback)
            dest=base/'prepared.ctl-bundle'
            embedded=app.hlt_modules['runner_migration_preflight']
            logs=[]
            def invoke(approved=True,target=dest):
                with patch.object(module.filedialog,'askopenfilename',
                                  side_effect=[str(f.path),str(outputs)]) as opens, \
                     patch.object(module.messagebox,'askyesno',return_value=approved) as consent, \
                     patch.object(module.filedialog,'asksaveasfilename',return_value=str(target)) as save:
                    app.migration_btn.invoke()
                    deadline=time.monotonic()+15
                    while app.busy and time.monotonic()<deadline:
                        root.update();time.sleep(.01)
                    assert not app.busy and not app.parquet_busy
                    assert not app.runner_execution_lock.locked()
                    assert opens.call_count==2 and consent.call_count==1
                    assert save.call_count==int(approved)
                    assert str(app.migration_btn.cget('state'))=='normal'
            with patch.object(app,'log',side_effect=logs.append), \
                 patch.object(embedded,'stage_backup_pair',wraps=embedded.stage_backup_pair) as stage:
                # Busy, held execution lock and active HLT must not prompt or stage.
                with patch.object(module.filedialog,'askopenfilename') as dialog:
                    app.busy=True
                    app.prepare_migration_backup()
                    app.busy=False
                    app.runner_execution_lock.acquire()
                    try: app.prepare_migration_backup()
                    finally: app.runner_execution_lock.release()
                    with patch.object(app.hlt_link,'blocks_update',return_value=True):
                        app.prepare_migration_backup()
                    dialog.assert_not_called()
                assert stage.call_count==0
                invoke(approved=False)
                assert not dest.exists() and stage.call_count==0
                existing_files={p.relative_to(base) for p in base.rglob('*')}
                invoke()
                assert stage.call_count==1 and dest.is_file()
                assert any('2/2' in line and '実行権なし' in line and '2026ロック中' in line for line in logs),logs
                with zipfile.ZipFile(dest) as z:
                    assert z.read(embedded.GUARD)==before[2]
                    assert 'outputs/extra.txt' not in z.namelist()
                    for name,raw in data.items():
                        assert z.read(embedded.OUTPUT_ROOT+name)==raw
                staged=dest.read_bytes()
                assert {p.relative_to(base) for p in base.rglob('*')}==existing_files|{dest.relative_to(base)}
                invoke()
                assert stage.call_count==2 and dest.read_bytes()==staged
                assert '停止' in logs[-1] and '上書き' in logs[-1],logs
                assert (f.path.read_bytes(),outputs.read_bytes(),f.raw)==before
                assert not app.hlt_link.blocks_update()
                assert 'ロック中' in app.research_lock_label.cget('text')
                assert all(str(f.root) not in line and str(base) not in line for line in logs)
        finally:
            root.destroy()
    print('MIGRATION_GUI_INERT_PASS')
finally:
    f.doCleanups()
'''
        result=subprocess.run([sys.executable,'-c',code,str(SOURCE)],
            capture_output=True,text=True,timeout=65)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('MIGRATION_GUI_INERT_PASS',result.stdout)

    def test_packaged_lab_store_direct_import_and_reopen(self):
        import subprocess,sys
        code=r'''import sys,tempfile,tkinter as tk,time
from pathlib import Path
from importlib.machinery import SourceFileLoader
from unittest.mock import patch
source=Path(sys.argv[1])
sys.path[:0]=[str(source.parent),str(source.parents[2]/'tests')]
module=SourceFileLoader("packaged_store_fixture",str(source)).load_module()
import test_runner_migration_preflight as fixture
f=fixture.PreflightTests('test_lab_owned_store_import_and_independent_reopen')
f.setUp()
try:
    outputs,data=f.output_pair()
    before=(f.path.read_bytes(),outputs.read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        dest=base/'research_store.sqlite'
        for restart in (False,True):
            root=tk.Tk();root.withdraw()
            try:
                app=module.DataDesktop(root,base/'existing.sqlite')
                for callback in root.tk.splitlist(root.tk.call('after','info')):
                    root.after_cancel(callback)
                logs=[]
                with patch.object(app,'log',side_effect=logs.append), \
                     patch.object(module.filedialog,'askopenfilename',side_effect=[str(f.path),str(outputs)]) as opens, \
                     patch.object(module.messagebox,'askyesno',return_value=True) as consent:
                    app.research_store_btn.invoke()
                    deadline=time.monotonic()+15
                    while app.busy and time.monotonic()<deadline:
                        root.update();time.sleep(.01)
                    assert not app.busy and not app.runner_execution_lock.locked()
                    assert dest.is_file()
                    assert opens.call_count==(0 if restart else 2)
                    assert consent.call_count==(0 if restart else 1)
                    assert any(('保存済み確認' if restart else '取込完了') in line and '実行権なし' in line for line in logs),logs
                    assert not list(base.glob('*.ctl-bundle'))
                    assert app.hlt_modules['runner_research_store'].inspect_store(dest,verify_artifacts=True)['hash_matches']==2
                    assert 'ロック中' in app.research_lock_label.cget('text')
            finally:
                root.destroy()
        assert (f.path.read_bytes(),outputs.read_bytes())==before
    print('LAB_STORE_GUI_PASS')
finally:
    f.doCleanups()
'''
        result=subprocess.run([sys.executable,'-c',code,str(SOURCE)],
            capture_output=True,text=True,timeout=65)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('LAB_STORE_GUI_PASS',result.stdout)

    def test_packaged_lab_readiness_uses_owned_store_not_legacy_route(self):
        import subprocess,sys
        code=r'''import sys,tempfile,tkinter as tk,time,json
from pathlib import Path
from importlib.machinery import SourceFileLoader
from unittest.mock import patch
source=Path(sys.argv[1])
sys.path[:0]=[str(source.parent),str(source.parents[2]/'tests')]
review=sys.argv[2]=="d3-review"
if review:
    import types
    sys.path.insert(0,str(source.parents[2]/'scripts'))
    import bundle_runner_continuation as bundler
    module=types.ModuleType("packaged_readiness_fixture")
    module.__file__=str(source)
    sys.modules[module.__name__]=module
    exec(compile(bundler.unsigned_product_review_source(),str(source),'exec'),module.__dict__)
else:
    module=SourceFileLoader("packaged_readiness_fixture",str(source)).load_module()
import test_runner_migration_preflight as fixture
f=fixture.PreflightTests('test_lab_owned_store_direct_pair_no_intermediate')
f.setUp()
try:
    outputs,data=f.output_pair()
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        root=tk.Tk();root.withdraw()
        try:
            app=module.DataDesktop(root,base/'existing.sqlite')
            for callback in root.tk.splitlist(root.tk.call('after','info')):
                root.after_cancel(callback)
            dest=base/'research_store.sqlite'
            store=app.hlt_modules['runner_research_store']
            store.import_pair(f.path,outputs,dest,approved=True,approved_artifacts=list(data))
            if review:
                # Only local artificial PREPARED state; no remote mutation.
                store.prepare_cutover(dest,cutover_id="c"*32,legacy_blob="a"*40,
                    legacy=dict(schema_version=1,status="idle",owner=None,task_ids=[],expires_utc=None),
                    retirement_digest="e"*64,authorized=lambda:True,retired=lambda d:d=="e"*64)
            before=dest.read_bytes()
            fakezip=base/'clean_A.zip';fakezip.write_bytes(b'not an archive')
            (base/'research_folders.local.json').write_text(json.dumps({'market_zips':[str(fakezip)]}),encoding='utf-8')
            deps={'checks':dict.fromkeys(module.CTL001_DEP_KEYS,'PASS')}
            routes={'parquet_route':'RECORDED_PASS','scientific_pipeline_route':'RECORDED_PASS'}
            logs=[]
            with patch.object(module,'ctl001_dependency_snapshot',return_value=deps), \
                 patch.object(module,'ctl001_existing_routes',return_value=routes), \
                 patch.object(module,'ctl001_startup_save',side_effect=AssertionError('legacy probe')) as legacy, \
                 patch.object(module,'control_plane_run',side_effect=AssertionError('remote probe')) as remote, \
                 patch.object(module,'dual_api',side_effect=AssertionError('network forbidden')) as network, \
                 patch.object(app,'get_token',side_effect=AssertionError('token prompt')) as token, \
                 patch.object(app,'log',side_effect=logs.append):
                app.start_ctl001_snapshot()
                deadline=time.monotonic()+15
                while app.busy and time.monotonic()<deadline:
                    root.update();time.sleep(.01)
                assert not app.busy and not app.ctl001_status_ready
                app.control_plane_btn.invoke()
                deadline=time.monotonic()+15
                while app.busy and time.monotonic()<deadline:
                    root.update();time.sleep(.01)
                assert not app.busy
                # No legacy remote polling, prompts or original DB access even
                # when an old history exists. The HLT path remains independent.
                with patch.object(module,'continuation_read',side_effect=AssertionError('old poll')) as old_poll:
                    app.auto_remote_poll()
                    app.run_dual_guard()
                    app.open_job_manager()
                    old_poll.assert_not_called()
                assert app.remote_auto_blocked
                assert '停止' in app.auto_remote_btn.cget('text')
                legacy.assert_not_called();remote.assert_not_called();token.assert_not_called();network.assert_not_called()
                if review:
                    assert sum('権限移行（保存記録のみ） PREPARED' in line for line in logs)==2,logs
                assert sum('専用DB PASS' in line and '登録ZIP 1件' in line and '実行権なし' in line for line in logs)==2,logs
            assert dest.read_bytes()==before
            assert fakezip.read_bytes()==b'not an archive'
            report=module.lab_execution_readiness(base,store,deps,routes)
            assert report['market_member_reads']==0 and report['authority']=='NONE'
            assert report['legacy_local_routes']=='PAUSED' and report['legacy_retirement']=='UNVERIFIED'
            if review:
                assert report['cutover_phase']=='PREPARED'
            # A damaged store also must not fall back to old writers.
            dest.write_bytes(b'incomplete fixture')
            report=module.lab_execution_readiness(base,store,deps,routes)
            assert report['store']=='FAIL' and report['legacy_local_routes']=='PAUSED'
            assert report['authority']=='NONE'
            assert report['execution']==report['holdout']=='LOCKED'
            if review:
                assert report['cutover_phase']=='UNVERIFIED'
            fakezip.unlink()
            assert module.lab_execution_readiness(base,store,deps,routes)['input_metadata']=='FAIL'
        finally:
            root.destroy()
    print('D3_CANDIDATE_GUI_READINESS PASS actual startup and management callback, local phase only, no network' if review else 'LAB_READINESS_PASS')
finally:
    f.doCleanups()
'''
        for mode, expected in (('released','LAB_READINESS_PASS'),
                               ('d3-review','D3_CANDIDATE_GUI_READINESS PASS')):
            with self.subTest(mode=mode):
                result=subprocess.run([sys.executable,'-c',code,str(SOURCE),mode],
                    capture_output=True,text=True,timeout=65)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn(expected,result.stdout)
                print(expected,flush=True)

if __name__=='__main__':
    unittest.main()
