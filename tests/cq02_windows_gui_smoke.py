"""Windows-only actual Tk startup/close from exact manifest-bound distribution.

An isolated temporary ledger and artificial setup identity only. No provider,
external API, socket bind, production token, actual execution grant or market.
The sole substituted UI interaction is the explicit artificial setup answer.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import tkinter as tk
from tkinter import messagebox

from verify_runner_zip_manifest import committed


def main():
    assert os.name == "nt", "Windows Tk smoke must run on Windows"
    manifest = json.loads(committed("operations/runner_release.json"))
    attempts = []
    def no_network(event, args):
        if event in ("socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto"):
            attempts.append(event)
            raise RuntimeError("SMOKE_NETWORK_FORBIDDEN")
    sys.addaudithook(no_network)
    sys.dont_write_bytecode = True
    with tempfile.TemporaryDirectory(prefix="ctl-cq02-gui-") as tmp:
        base = Path(tmp).resolve()
        dist = base / "dist"
        dist.mkdir()
        data = base / "isolated-ledger"
        data.mkdir()
        for name, digest in manifest["files"].items():
            raw = committed("operations/runner_dist/" + name)
            assert hashlib.sha256(raw).hexdigest() == digest, name
            (dist / name).write_bytes(raw)
        sys.path.insert(0, str(dist))
        ns = runpy.run_path(str(dist / "START_GUI.pyw"), run_name="cq02_installed_smoke")
        assert ns["VERSION"] == manifest["version"]
        failures = []

        def launch(exercise, *, namespace=ns):
            root = tk.Tk()
            root.report_callback_exception = lambda exc, value, tb: (failures.append(value), root.quit())
            app = namespace["DataDesktop"](root, data / "jobs.sqlite3")
            assert app.session is None and not app.auto_update.get()
            assert app.saved_token == "" and not app.resident
            def check():
                root.update_idletasks()
                assert root.winfo_exists() and app.hlt_btn.winfo_exists()
                assert app.hlt_evidence_btn.winfo_exists()
                exercise(app)
                assert not app.hlt_link.blocks_update() and not app.busy
                app.close()
            root.after(0, check)
            def timeout():
                failures.append(RuntimeError("SMOKE_TIMEOUT"))
                root.quit()
            root.after(5000, timeout)
            root.mainloop()
            if failures:
                try:root.destroy()
                except tk.TclError:pass
                raise failures[0]
            assert app.exit_code == 0 and app.closing

        def first(app):
            assert not app.hlt_v2_selected
            assert not any(n.startswith("runner_hlt_v2_") for n in app.hlt_modules)
            # Only the fixture's in-memory auth identity is needed for setup.
            # Do not use Vault.save or provide a real GitHub credential.
            token = "artificial-qa-gui-setup"
            app.saved_token = token
            app.token.set(token)
            calls = []
            old = messagebox.askyesnocancel
            def choose(title, text, **kw):
                assert title == "Hub通信方式"
                calls.append(title)
                return True
            messagebox.askyesnocancel = choose
            try:app.hlt_btn.invoke()
            finally:messagebox.askyesnocancel = old
            assert calls == ["Hub通信方式"]
            assert app.hlt_v2_selected
            desk = app.hlt_modules["runner_hlt_v2_desktop"]
            pairing = app.hlt_modules["runner_hlt_v2_pairing"]
            root = data / desk.FOLDER
            rec = pairing.load(root)
            assert rec["schema"] == 2
            assert (root / pairing.NAME).is_file()
            assert rec["key_hex"].encode("ascii") not in (root / pairing.NAME).read_bytes()
            assert (root / desk.SETUP_CONSENT).is_file()
            assert not (root / desk.EXECUTION_CONSENT).exists()
            assert not (root / desk.EXECUTION_CLAIM).exists()
            assert not (root / desk.cycles.SESSION).exists()
            assert not (root / desk.journal.NAME).exists()
            # With no saved token, the actual polling callback must not bind.
            app.saved_token = ""
            app.token.set("")
            app.hlt_poll()
            assert app.hlt_link.lifecycle is None
            assert app.hlt_btn.cget("text") == "Hub連携 v2"
            assert not (data / "token.dpapi").exists()
            print("CQ02_WINDOWS_TK_SETUP PASS actual_widgets actual_DPAPI setup_only no_grant", flush=True)

        launch(first)
        setup_root = data / "hlt_v2"
        preserved = {str(p.relative_to(setup_root)):p.read_bytes()
                     for p in setup_root.rglob("*") if p.is_file()}

        def reopen(app):
            assert app.hlt_v2_selected
            assert app.hlt_link.lifecycle is None
            app.hlt_poll()
            app.auto_remote_poll()
            assert app.hlt_link.lifecycle is None
            assert app.remote_auto_blocked
            assert ("v2", setup_root) in app.hlt_evidence_sources()
            dialog = app.hlt_evidence_window()
            assert dialog is not None and dialog.winfo_exists()
            dialog.destroy()
            assert preserved == {str(p.relative_to(setup_root)):p.read_bytes()
                                 for p in setup_root.rglob("*") if p.is_file()}
            assert not attempts

        launch(reopen)
        assert not attempts
        assert preserved == {str(p.relative_to(setup_root)):p.read_bytes()
                             for p in setup_root.rglob("*") if p.is_file()}
        assert not (data / "token.dpapi").exists()
        print("CQ02_WINDOWS_TK_SMOKE PASS six_manifest_files real_Tk two_launches DPAPI no_token no_grant no_network immutable_setup", flush=True)

        # Keep the signed distribution test above unchanged. Exercise the
        # actual generated unsigned candidate in the same disposable data
        # root, not a source extraction or an installation over user files.
        repo = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("rcv01_gui_smoke_bundle",
            repo / "scripts/bundle_runner_continuation.py")
        bundler = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bundler)
        candidate = dist / "RCV01_REVIEW.pyw"
        candidate.write_text(bundler.unsigned_product_review_source(), encoding="utf-8")
        candidate_ns = runpy.run_path(str(candidate), run_name="rcv01_unsigned_gui_smoke")
        assert candidate_ns["VERSION"] == manifest["version"]
        # A retained malformed proposal is not authority. Its presence must
        # conservatively prevent ordinary setup/start even before first poll.
        marker = data / "rcv01-activation-proposal-review.json"
        marker.write_bytes(b"disposable invalid proposal")
        def snapshot():
            return {p.relative_to(setup_root).as_posix():p.read_bytes()
                    for p in setup_root.rglob("*") if p.is_file()}
        def review_hold(app):
            assert app.hlt_v2_selected
            assert app.hlt_link.lifecycle is None
            assert not app.hlt_link.recovery_waiting_start()
            def forbidden(*args, **kwargs):
                raise AssertionError("unexpected approval or ordinary setup dialog")
            old = (messagebox.askyesno, messagebox.askyesnocancel)
            messagebox.askyesno = messagebox.askyesnocancel = forbidden
            try:
                app.hlt_btn.invoke()
                app.hlt_poll()
                app.hlt_btn.invoke()
            finally:
                messagebox.askyesno, messagebox.askyesnocancel = old
            assert app.hlt_link.blocked
            assert "HOLD_REVIEW" in app.hlt_link.status
            assert app.hlt_link.lifecycle is None
            assert not app.hlt_link.blocks_update()
            assert not app.busy and not app.parquet_busy
            assert not (data / "hlt_v2_trials").exists()
            assert snapshot() == preserved
            assert marker.read_bytes() == b"disposable invalid proposal"
            assert not attempts
        launch(review_hold, namespace=candidate_ns)
        launch(review_hold, namespace=candidate_ns)
        assert snapshot() == preserved
        assert marker.read_bytes() == b"disposable invalid proposal"
        assert not (data / "token.dpapi").exists()
        assert not attempts
        for name, digest in manifest["files"].items():
            assert hashlib.sha256((dist / name).read_bytes()).hexdigest() == digest
        print("RCV01_WINDOWS_CANDIDATE_GUI_HOLD PASS actual Tk settings before poll, two closes/restarts, immutable setup and retained proposal, signed files unchanged, no network", flush=True)


if __name__ == "__main__":
    main()
