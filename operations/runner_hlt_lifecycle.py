"""Trusted desktop lifecycle for an already authorized LocalCycleHost.

No automatic pairing/grant creation, GUI calls, scheduler or network discovery.
Desktop must reserve its existing busy/update gates before start and hold
them until drain succeeds. Closing a listener is not revocation of consent.
"""
import threading


class ListenerLifecycle:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self._lock = threading.Lock()
        self._server = None
        self._thread = None
        self._drain = None
        self._failed = False

    def start(self):
        with self._lock:
            if self._server is not None or self._drain is not None or self._failed:
                raise ValueError('HLT_LIFECYCLE_BOUND')
            server = self.host.listener(self.port)
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={'poll_interval':0.1}, daemon=False)
            self._server, self._thread = server, thread
            try:
                thread.start()
            except BaseException:
                server.server_close()
                self._failed = True
                raise

    def blocks_update(self):
        # Even an unexpected listener exit needs explicit worker drain.
        with self._lock:
            return self._server is not None or self._failed

    def begin_drain(self):
        """Asynchronous local shutdown; do not block Tk or cancel a saved grant."""
        with self._lock:
            if self._server is None or self._drain is not None or self._failed:
                return
            server, thread = self._server, self._thread

            def drain():
                try:
                    server.shutdown()
                    server.server_close()
                    thread.join()
                except BaseException:
                    with self._lock:
                        self._failed = True
                    return
                with self._lock:
                    self._server = None
                    self._thread = None

            self._drain = threading.Thread(target=drain, daemon=False)
            try:
                self._drain.start()
            except BaseException:
                self._failed = True
                raise

    def drained(self):
        """True only after shutdown and all request workers have returned."""
        with self._lock:
            return self._server is None and not self._failed
