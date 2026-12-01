"""Version 2 host/listener source candidate for the fixed synthetic profile.

Reuse v1 loopback lifecycle, bounded workers and generic refusals without
changing its endpoint. No automatic startup, pairing, grant, or real data.
The host caller owns lifecycle, trusted current grant and all writer locks.
"""
import re
from http.server import ThreadingHTTPServer
import threading

import runner_hlt_http as legacy
import runner_hlt_v2_wire as codec
import runner_hlt_v2_rpc as dispatcher
import runner_hlt_v2_receiver as receiver
import runner_hlt_v2_journal as journal

PATH="/hlt/v2/rpc"


class Handler(legacy._Handler):
    route=PATH
    ceiling=codec.LIMIT

    def _route(self):
        return self.route,self.ceiling,self.server.dispatch

    def do_POST(self):
        self.close_connection=True
        route,ceiling,dispatch=self._route()
        expected_host="127.0.0.1:%d"%self.server.server_port
        headers=self.headers
        lengths=headers.get_all("Content-Length",[])
        if (self.requestline.split()[1:2]!=[route] or self.path!=route
                or headers.get_all("Host",[])!=[expected_host]
                or headers.get_all("Content-Type",[])!=["application/json"]
                or any(headers.get_all(name,[]) for name in
                    ("Origin","Transfer-Encoding","Expect","Content-Encoding"))
                or len(lengths)!=1 or re.fullmatch("[0-9]{1,6}",lengths[0]) is None
                or not 0<int(lengths[0])<=ceiling):
            self.send_error(400);return
        try:
            raw=self.rfile.read(int(lengths[0]))
            if len(raw)!=int(lengths[0]):raise ValueError("MALFORMED:LENGTH")
            reply=dispatch(raw)
            if type(reply) is not bytes or not 0<len(reply)<=ceiling:
                raise ValueError("CAPACITY:RESPONSE")
        except (ValueError,OSError,RecursionError):
            self.send_error(400);return
        except Exception:
            self.send_error(500);return
        self._reply(200,reply,"application/json")


class LoopbackServer(legacy.LoopbackServer):
    def __init__(self,port,dispatch,*,fixture_ephemeral=False,handler=Handler):
        if (type(port) is not int or not (1<=port<=65535 or
                (port==0 and fixture_ephemeral is True)) or not callable(dispatch)):
            raise ValueError("MALFORMED:LISTENER_CONFIG")
        self.dispatch=dispatch
        self._slots=threading.BoundedSemaphore(4)
        ThreadingHTTPServer.__init__(self,("127.0.0.1",port),handler)


class Host:
    """Immutable contract binding plus existing dispatcher, not a grant.

    Fresh connection proofs can be renewed for the same contract. Invalid
    or different pins fail before calling the dispatcher (including stop).
    Old independently authenticated stop is still a separate host route.
    """
    def __init__(self,*,fixture_ephemeral=False,**args):
        if type(fixture_ephemeral) is not bool:raise ValueError('MALFORMED:LISTENER_CONFIG')
        self._fixture_ephemeral=fixture_ephemeral
        self._args=dict(args)
        self._pin=args["pin"]
        self._binding=receiver.read_binding(self._pin,args["pairing"],args["session"]["session_id"])
        b=self._binding
        journal.status(args["root"],b["pairing_id"],b["session_id"],b["profile_sha256"],
                       contract_sha256=b["contract_sha256"])
        self._args["pin"]=self.read_binding

    def read_binding(self):
        if receiver.read_binding(self._pin,self._binding["pairing_id"],
                                 self._binding["session_id"])!=self._binding:
            raise ValueError("PROFILE_MISMATCH")
        return dict(self._binding)

    def dispatch(self,raw):
        self.read_binding()
        return dispatcher.dispatch(raw,**self._args)

    def listener(self,port):
        # Existing ListenerLifecycle uses this interface. Recheck before bind;
        # do not provision a pairing, a new journal or a new grant on startup.
        self.read_binding()
        return LoopbackServer(port,self.dispatch,fixture_ephemeral=self._fixture_ephemeral)
