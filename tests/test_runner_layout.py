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
                 'run_market_catalog','open_market_selection','run_synthetic_research','run_footer_probe','toggle_remote_auto','run_batch_adapter_probe','run_control_plane','open_job_manager','run_dual_guard','open_diagnostics','hlt_settings','prepare_migration_backup')
        for name in methods:
            setattr(owner,name,lambda n=name:calls.append(n))
        scope['install_runner_controls'](owner)
        names=('folder_btn','probe_btn','ohlcv_btn','parquet_btn','catalog_btn','selection_btn','synthetic_run_btn','footer_probe_btn','auto_remote_btn','batch_adapter_btn','control_plane_btn','job_manager_btn','dual_guard_btn','diag_btn','hlt_btn','migration_btn')
        main_names=('folder_btn','catalog_btn','selection_btn','job_manager_btn','control_plane_btn','migration_btn')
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

if __name__=='__main__':
    unittest.main()
