"""Desktop synthetic mailbox; resident polling only while this window is running."""
import json
import os
import queue
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path
import webbrowser
import sys
from app_version import VERSION
from vault import Vault, atomic
import api_bridge as b
import synthetic_mailbox as m


def ledger_path():
    directory = Path(os.environ.get('LOCALAPPDATA') or str(Path.home())) / 'CTL_Synthetic_Mailbox_v1'
    directory.mkdir(exist_ok=True, parents=True)
    return directory / 'jobs.sqlite3'


def inspect_job(path, raw, compute=False, post=False, token=None, transport=b.api, cancel=None):
    obj = m.decode(raw); digest = m.identity(raw); job = obj['job']
    def stopped(): return cancel is not None and cancel.is_set()
    l = m.Ledger(path)
    try:
        row = l.lookup(job, digest)
        if row is None and compute and not stopped():
            l.claim(job, digest)
            report = m.calculate(obj, digest)
            l.transition(job, digest, 'COMPUTING', 'COMPUTED', json.dumps(report, sort_keys=True))
            row = l.lookup(job, digest)
        if row and row[1] == 'COMPUTED':
            report = m.validate_result(obj, digest, json.loads(row[2]))
            if post and not stopped():
                if not token or not b.valid_token(token): raise b.Blocked('AUTH_REQUIRED')
                l.transition(job, digest, 'COMPUTED', 'POST_PENDING')
                # After the durable pending claim there is never an automatic retry.
                cid = m.publish(obj, digest, report, token, transport)
                l.transition(job, digest, 'POST_PENDING', 'POSTED', comment_id=cid)
                row = l.lookup(job, digest)
        if row and row[1] == 'POSTED':
            m.validate_result(obj, digest, json.loads(row[2]))
            if type(row[3]) is not int or row[3] <= 0: raise b.Blocked('INVALID_COMMENT_ID')
        return {'job':job, 'digest':digest, 'state':row[1] if row else 'NEW',
                'report':json.loads(row[2]) if row and row[1] in ('COMPUTED','POSTED') else None,
                'comment_id':row[3] if row and row[1]=='POSTED' else None, 'obj':obj}
    finally: l.close()


def history(path):
    l=m.Ledger(path)
    try:
        return l.db.execute('SELECT job,state,comment_id FROM synthetic_jobs ORDER BY rowid DESC LIMIT 100').fetchall()
    finally: l.close()


class Desktop:
    def __init__(self, root, path, fetch=m.fetch, transport=b.api, session=None, vault=None):
        self.root, self.path, self.fetch, self.transport = root, path, fetch, transport
        self.session=Path(session) if session is not None else None; self.update_disabled=Path(path).parent / "auto_update.disabled"; self.vault=vault or Vault(Path(path).parent / "token.dpapi"); self.exit_code=0; self.update_exiting=False; self.saved_token=""
        self.raw=None; self.current=None; self.busy=False; self.resident=False; self.session_post=False
        self.cancel=threading.Event(); self.q=queue.Queue(); self.due=None; self.closing=False
        self.status=tk.StringVar(value='待機中'); self.job=tk.StringVar(value='未取得'); self.state=tk.StringVar(value='—')
        self.interval=tk.StringVar(value='60'); self.auto_post=tk.BooleanVar(value=False)
        self.token=tk.StringVar(); self.clock=tk.StringVar(value='常駐 OFF'); self.keep_token=tk.BooleanVar(value=True); self.auto_update=tk.BooleanVar(value=self.session is not None and not self.update_disabled.exists())
        root.title('Chappy Trading Lab | Runner '+VERSION); root.geometry('1100x800'); root.minsize(850,650)
        root.protocol('WM_DELETE_WINDOW',self.close)
        style=ttk.Style(root); style.configure('Title.TLabel',font=('TkDefaultFont',18,'bold')); style.configure('Stat.TLabel',font=('TkDefaultFont',13,'bold'))
        top=ttk.Frame(root,padding=16); top.pack(fill='both',expand=True)
        ttk.Label(top,text='Chappy Trading Lab',style='Title.TLabel').pack(anchor='w')
        ttk.Label(top,text='研究ランナー '+VERSION+'  /  人工データ専用・実市場 / 2026封印データには未接続').pack(anchor='w',pady=(2,12))
        stats=ttk.Frame(top); stats.pack(fill='x')
        for i,(label,var) in enumerate([('現在の課題',self.job),('実行状態',self.state),('常駐状態',self.clock)]):
            card=ttk.LabelFrame(stats,text=label,padding=10); card.grid(row=0,column=i,sticky='ew',padx=4); stats.columnconfigure(i,weight=1)
            ttk.Label(card,textvariable=var,style='Stat.TLabel').pack(anchor='w')
        controls=ttk.LabelFrame(top,text='操作',padding=10); controls.pack(fill='x',pady=10)
        self.fetch_btn=ttk.Button(controls,text='課題を取得',command=self.manual_fetch); self.fetch_btn.pack(side='left',padx=3)
        self.run_btn=ttk.Button(controls,text='承認して実行',command=self.manual_run); self.run_btn.pack(side='left',padx=3)
        self.post_btn=ttk.Button(controls,text='結果を投稿',command=self.manual_post); self.post_btn.pack(side='left',padx=3)
        self.link_btn=ttk.Button(controls,text='GitHubで確認',command=self.open_result); self.link_btn.pack(side='right',padx=3)
        service=ttk.LabelFrame(top,text='常駐モード（起動中のみ・最小化OK）',padding=10); service.pack(fill='x',pady=(0,10))
        bar=ttk.Frame(service); bar.pack(fill='x')
        ttk.Label(bar,text='確認間隔（秒）').pack(side='left'); self.interval_box=ttk.Combobox(bar,textvariable=self.interval,values=('30','60','120','300','600'),state='readonly',width=7); self.interval_box.pack(side='left',padx=6)
        self.start_btn=ttk.Button(bar,text='常駐開始',command=self.start); self.start_btn.pack(side='left',padx=5)
        self.stop_btn=ttk.Button(bar,text='停止',command=self.stop); self.stop_btn.pack(side='left',padx=5)
        self.auto_cb=ttk.Checkbutton(bar,text='人工結果を自動投稿する（公開PR #7）',variable=self.auto_post); self.auto_cb.pack(side='left',padx=8)
        auth=ttk.Frame(service); auth.pack(fill='x',pady=(10,0)); ttk.Label(auth,text='GitHubトークン').pack(side='left')
        self.token_entry=ttk.Entry(auth,textvariable=self.token,show='*',exportselection=False,width=30); self.token_entry.pack(side='left',fill='x',expand=True,padx=5)
        self.paste_btn=ttk.Button(auth,text='貼り付け',command=self.paste); self.paste_btn.pack(side='left'); self.clear_btn=ttk.Button(auth,text='消去',command=self.clear_token); self.clear_btn.pack(side='left',padx=4)
        self.save_btn=ttk.Button(auth,text='暗号化保存',command=self.save_token); self.save_btn.pack(side='left',padx=3)
        opts=ttk.Frame(service); opts.pack(fill='x',pady=(5,0))
        self.keep_cb=ttk.Checkbutton(opts,text='トークンを保持（Windows DPAPI）',variable=self.keep_token,command=self.toggle_keep); self.keep_cb.pack(side='left')
        self.update_cb=ttk.Checkbutton(opts,text='自動更新（署名確認済みの専用GitHub配布ブランチ）',variable=self.auto_update,command=self.toggle_update); self.update_cb.pack(side='left',padx=15)
        if self.session is None: self.update_cb.configure(state='disabled')
        ttk.Label(service,text='常駐開始時に範囲を承認。停止・終了で新規処理を停止。投稿結果不明時は自動再送しません。',wraplength=950).pack(anchor='w',pady=(7,0))
        panes=ttk.Panedwindow(top,orient='horizontal'); panes.pack(fill='both',expand=True)
        left=ttk.Labelframe(panes,text='課題 / 計算結果',padding=8); right=ttk.Labelframe(panes,text='実行履歴 / ログ',padding=8); panes.add(left,weight=3); panes.add(right,weight=2)
        self.preview=self.text_area(left,18); self.tree=ttk.Treeview(right,columns=('state','comment'),show='tree headings',height=6); self.tree.heading('#0',text='課題'); self.tree.heading('state',text='状態'); self.tree.heading('comment',text='投稿ID'); self.tree.column('#0',width=125); self.tree.column('state',width=105); self.tree.column('comment',width=95); self.tree.pack(fill='x'); self.logbox=self.text_area(right,8)
        ttk.Label(top,textvariable=self.status,wraplength=950).pack(anchor='w',pady=(8,0))
        self.refresh_history()
        try:
            self.saved_token=self.vault.load(); self.token.set(self.saved_token)
            if self.saved_token: self.log('保存済みトークンを復元しました。')
        except Exception: self.log('トークンを復元できません。再入力してください。')
        self.buttons(); self.after_id=self.root.after(100,self.drain)
        if self.session is not None:
            self.toggle_update()
            self.restore_session()
            # Signal readiness only after UI and ledger initialization, before resuming network jobs.
            history(self.path)
            atomic(self.session/'ready',b'1')
    def text_area(self,parent,height):
        f=ttk.Frame(parent); f.pack(fill='both',expand=True,pady=4); t=tk.Text(f,height=height,wrap='word',state='disabled',font=('TkFixedFont',10)); s=ttk.Scrollbar(f,command=t.yview); t.configure(yscrollcommand=s.set); s.pack(side='right',fill='y'); t.pack(side='left',fill='both',expand=True); return t
    def write(self,t,txt,append=False):
        t.configure(state='normal');
        if not append: t.delete('1.0','end')
        t.insert('end',txt); t.see('end' if append else '1.0'); t.configure(state='disabled')
    def log(self,txt):
        self.status.set(txt); self.write(self.logbox,time.strftime('%H:%M:%S')+'  '+txt+'\n',True)
    def refresh_history(self):
        try: rows=history(self.path)
        except (sqlite3.Error,OSError): self.log('履歴を読めません。'); return
        self.tree.delete(*self.tree.get_children())
        for job,state,cid in rows: self.tree.insert('','end',text=job,values=(state,cid or '—'))
    def buttons(self):
        manual=not self.busy and not self.resident and not self.closing
        for w,on in [(self.fetch_btn,manual),(self.run_btn,manual and self.current is not None and self.current['state']=='NEW'),(self.post_btn,manual and self.current is not None and self.current['state']=='COMPUTED'),(self.link_btn,self.current is not None and self.current['comment_id'] is not None),(self.start_btn,manual),(self.stop_btn,self.resident),(self.auto_cb,manual),(self.paste_btn,manual),(self.clear_btn,manual),(self.token_entry,manual),(self.save_btn,manual),(self.keep_cb,manual),(self.update_cb,self.session is not None and not self.closing)]: w.configure(state='normal' if on else 'disabled')
        self.interval_box.configure(state='readonly' if manual else 'disabled')
    def paste(self):
        try: value=self.root.clipboard_get().strip()
        except tk.TclError: self.log('クリップボードを読み取れません。'); return
        if not b.valid_token(value): self.log('fine-grained token の形式ではありません。'); return
        self.token.set(value)
        if self.keep_token.get(): self.save_token()
        else: self.log('トークンを入力しました（非保存）。')
    def save_token(self):
        value=self.token.get().strip()
        if not b.valid_token(value): self.log('有効な形式のトークンを入力してください。'); return False
        if not self.keep_token.get(): self.log('保持を有効にしてください。'); return False
        try: self.vault.save(value); self.saved_token=value; self.log('トークンをWindows DPAPIで暗号化保存しました。'); return True
        except Exception: self.log('暗号化保存できません。平文は保存しません。'); return False
    def clear_token(self):
        self.token.set(''); self.saved_token=''
        try: self.vault.clear(); self.log('トークンと暗号化保存を消去しました。')
        except OSError: self.log('保存済みトークンを消去できません。再試行してください。')
    def toggle_keep(self):
        if not self.keep_token.get():
            try: self.vault.clear(); self.saved_token=''; self.log('トークンの永続保持を解除しました。')
            except OSError: self.keep_token.set(True); self.log('保存を解除できませんでした。')
    def toggle_update(self):
        if self.session is None: return
        try:
            if self.auto_update.get():
                self.update_disabled.unlink(missing_ok=True); atomic(self.session/'enabled',b'1')
            else:
                (self.session/'enabled').unlink(missing_ok=True); atomic(self.update_disabled,b'1')
        except OSError: self.log('更新設定を変更できません。')
    def restore_session(self):
        try:
            data=json.loads((self.session/'resume.json').read_text(encoding='utf-8'))
            if set(data)!={'resident','post','interval','update'} or any(type(data[k]) is not bool for k in ('resident','post','update')) or data['interval'] not in ('30','60','120','300','600'): raise ValueError()
        except FileNotFoundError: return
        except Exception: self.log('更新前の状態を復元できません。'); return
        self.interval.set(data['interval']); self.auto_update.set(data['update']); self.toggle_update()
        self.auto_post.set(data['post'] and bool(self.saved_token))
        if data['resident']:
            if data['post'] and not self.saved_token: self.log('更新後の自動投稿は停止しました。トークンを再入力して常駐を開始してください。'); return
            self.resident=True; self.session_post=data['post']; self.cancel=threading.Event(); self.due=time.monotonic()+3; self.log('更新前の常駐設定を復元しました。'); self.buttons()
    def update_tick(self):
        if self.session is None or self.closing: return False
        status=self.session/'status.json'
        if status.exists():
            try:
                msg=json.loads(status.read_text(encoding='utf-8'))['message']; status.unlink(missing_ok=True); self.log(msg)
            except Exception: pass
        if not self.auto_update.get() or self.busy or not (self.session/'update.json').exists(): return False
        # Never interrupt active computation or an in-flight public POST.
        if self.current and self.current['state'] in ('COMPUTING','POST_PENDING'): return False
        data={'resident':self.resident,'post':self.session_post,'interval':self.interval.get(),'update':self.auto_update.get()}
        try: atomic(self.session/'resume.json',json.dumps(data).encode())
        except OSError: self.log('更新状態の保存に失敗。現行版を続行します。'); return False
        self.exit_code=75; self.update_exiting=True; self.closing=True; self.cancel.set(); self.token.set(''); self.root.destroy(); return True
    def get_token(self):
        value=self.token.get().strip()
        if not b.valid_token(value): self.log('有効な形式のトークンを入力してください。'); return None
        if self.keep_token.get() and value!=self.saved_token: self.save_token()
        return value
    def show(self,result):
        old=self.current; self.current=result; self.job.set(result['job']); self.state.set(result['state']); self.write(self.preview,json.dumps({'manifest':result['obj'],'manifest_sha256':result['digest'],'report':result['report'],'comment_id':result['comment_id']},indent=2,ensure_ascii=False))
        if not old or (old['job'],old['state'],old['digest'])!=(result['job'],result['state'],result['digest']): self.log(result['job']+' / '+result['state'])
    def work(self,kind,token=None):
        if self.busy or self.closing: return
        self.busy=True; self.buttons(); raw=self.raw; cancel=self.cancel
        def task():
            try:
                payload=self.fetch() if kind=='fetch' else raw
                result=inspect_job(self.path,payload,compute=kind=='compute',post=kind=='post',token=token,transport=self.transport,cancel=cancel)
                self.q.put(('ok',kind,payload,result))
            except Exception as exc:
                # Never render arbitrary exception text, request headers or tokens.
                if isinstance(exc,b.HTTPBlocked): msg='HTTP '+str(exc.code)+' / '+exc.category
                elif isinstance(exc,b.Blocked): msg=str(exc) if __import__('re').fullmatch(r'[A-Z0-9_]+',str(exc)) else 'BLOCKED'
                else: msg='LOCAL_OR_NETWORK_ERROR'
                self.q.put(('error',kind,None,msg))
        threading.Thread(target=task,daemon=True).start()
    def manual_fetch(self): self.cancel=threading.Event(); self.work('fetch')
    def manual_run(self):
        if self.current and self.current['state']=='NEW' and messagebox.askyesno('実行承認','表示中の人工データ課題を実行しますか？',parent=self.root): self.cancel=threading.Event(); self.work('compute')
    def manual_post(self):
        token=self.get_token()
        if token and self.current and self.current['state']=='COMPUTED' and messagebox.askyesno('公開投稿','この人工データの結果を公開PR #7へ投稿しますか？',parent=self.root): self.cancel=threading.Event(); self.work('post',token)
    def start(self):
        if self.busy or self.resident: return
        post=self.auto_post.get()
        if post and not self.get_token(): return
        msg='この起動中、指定ブランチの厳格な人工データ課題を定期取得し、新規IDを自動計算します。\n実データ・コード実行・共有リースは対象外です。\n'+('人工データ結果を公開PR #7へ自動投稿します。' if post else '自動投稿はしません。')+'\n開始しますか？'
        if not messagebox.askyesno('常駐実行の承認',msg,parent=self.root): return
        self.resident=True; self.session_post=post; self.cancel=threading.Event(); self.clock.set('常駐 ON'); self.log('常駐開始'); self.work('fetch')
    def stop(self):
        self.resident=False; self.session_post=False; self.cancel.set(); self.due=None; self.clock.set('常駐 OFF'); self.log('停止：新規処理は開始しません。進行中の通信は完了待ち。'); self.buttons()
    def schedule(self):
        if self.resident: self.due=time.monotonic()+int(self.interval.get())
    def drain(self):
        try:
            while True:
                ok,kind,raw,result=self.q.get_nowait(); self.busy=False
                if ok=='ok':
                    self.raw=raw; self.show(result); self.refresh_history()
                    if self.resident and not self.closing and not self.cancel.is_set():
                        if result['state']=='NEW': self.work('compute')
                        elif result['state']=='COMPUTED' and self.session_post:
                            token=self.get_token()
                            if token: self.work('post',token)
                            else: self.stop()
                        elif result['state'] in ('POST_PENDING','COMPUTING'): self.stop(); self.log('未確定の履歴があります。自動再実行・再投稿はしません。')
                        else: self.schedule()
                else:
                    self.raw=None; self.current=None; self.state.set('BLOCKED'); self.refresh_history()
                    if self.resident: self.stop()
                    self.log('停止 / '+result+'（投稿時はPR #7を確認）')
                self.buttons()
        except queue.Empty: pass
        if self.closing and not self.busy: self.token.set(''); self.root.destroy(); return
        if self.update_tick(): return
        if self.resident and not self.busy and self.due is not None:
            remain=max(0,int(self.due-time.monotonic())); self.clock.set('次回 '+str(remain)+' 秒')
            if time.monotonic()>=self.due: self.due=None; self.work('fetch')
        self.after_id=self.root.after(100,self.drain)
    def open_result(self):
        if self.current and self.current['comment_id']: webbrowser.open('https://github.com/'+b.REPO+'/pull/7#issuecomment-'+str(self.current['comment_id']))
    def close(self):
        if self.busy and not messagebox.askyesno('終了','処理中です。新規処理を停止し、進行中の通信が終了してから閉じますか？',parent=self.root): return
        self.closing=True; self.stop(); self.token.set(''); self.buttons()
        if not self.busy:
            self.root.after_cancel(self.after_id); self.root.destroy()


def main():
    session=None
    if len(sys.argv)==3 and sys.argv[1]=='--ctl-session': session=Path(sys.argv[2])
    root=tk.Tk(); app=Desktop(root,ledger_path(),session=session); root.mainloop(); raise SystemExit(app.exit_code)

if __name__=='__main__': main()
