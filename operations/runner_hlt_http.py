"""Fixed loopback HTTP boundary for HLT v1. No automatic startup or pairing.

Trusted host supplies an authenticated dispatcher with durable replay checks.
The caller owns server lifecycle, permission, stop and update coordination.
No endpoint discovery, credentials in logs, public bind or arbitrary routing.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import socket
import threading

from runner_hlt_wire import LIMIT


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_args):
        pass

    def _reply(self, code, body, content_type):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # BaseHTTPRequestHandler otherwise reflects portions of request text.
        self._reply(code, b'REFUSED', 'text/plain')

    def do_POST(self):
        self.close_connection = True
        expected_host = '127.0.0.1:%d' % self.server.server_port
        headers = self.headers
        lengths = headers.get_all('Content-Length', [])
        if (self.requestline.split()[1:2] != ['/hlt/v1/rpc'] or
                self.path != '/hlt/v1/rpc' or
                headers.get_all('Host', []) != [expected_host] or
                headers.get_all('Content-Type', []) != ['application/json'] or
                any(headers.get_all(name, []) for name in
                    ('Origin', 'Transfer-Encoding', 'Expect', 'Content-Encoding')) or
                len(lengths) != 1 or re.fullmatch('[0-9]{1,6}', lengths[0]) is None or
                not 0 < int(lengths[0]) <= LIMIT):
            self.send_error(400)
            return
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError('HLT_HTTP_LENGTH')
            response = self.server.dispatch(raw)
            if type(response) is not bytes or not 0 < len(response) <= LIMIT:
                raise ValueError('HLT_HTTP_RESPONSE')
        except (ValueError, OSError, RecursionError):
            self.send_error(400)
            return
        except Exception:
            self.send_error(500)
            return
        self._reply(200, response, 'application/json')


class LoopbackServer(ThreadingHTTPServer):
    """Fixed IPv4 localhost. Bounded workers leave room for independent stop.

    Caller must stop accepting connections and drain workers before updating.
    The listener itself never calls serve_forever or creates a session.
    """
    address_family = socket.AF_INET
    # POSIX TIME_WAIT can outlive a fully drained previous process. Permit
    # rebinding the same localhost address, not simultaneous listening.
    # Windows SO_REUSEADDR has different semantics; leave it disabled there.
    allow_reuse_address = os.name == 'posix'
    allow_reuse_port = False
    daemon_threads = False
    block_on_close = True
    request_queue_size = 8

    def __init__(self, port, dispatch):
        if type(port) is not int or not 1 <= port <= 65535 or not callable(dispatch):
            raise ValueError('HLT_LISTENER_CONFIG')
        self.dispatch = dispatch
        self._slots = threading.BoundedSemaphore(4)
        super().__init__(('127.0.0.1', port), _Handler)

    def process_request(self, request, address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        # Do not print request content, local paths or exception tracebacks.
        pass
