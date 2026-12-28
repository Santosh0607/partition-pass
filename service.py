"""Trusted single-host partition lab. IPv4 loopback only; no external dependencies."""
import argparse
import http.client
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import re
import socket
import sqlite3
import sys

from partition_pass import Authority, Edge, ident, fields, integer

LOOP = "127.0.0.1"
MAX_BODY = 4096
MAX_SEQ = 2**31


def compact(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def parse(data):
    if len(data)>MAX_BODY: raise ValueError("body too large")
    def pairs(items):
        d={}
        for k,v in items:
            if k in d: raise ValueError("duplicate field")
            d[k]=v
        return d
    def bad_number(_): raise ValueError("nonfinite number")
    try:
        obj=json.loads(data.decode("utf-8"),object_pairs_hook=pairs,parse_constant=bad_number)
    except (UnicodeError,RecursionError) as exc: raise ValueError("invalid JSON") from exc
    if type(obj) is not dict: raise ValueError("JSON object required")
    return obj


def init_lab(folder,capacity=10):
    integer(capacity,0)
    p=Path(folder);p.mkdir(mode=0o700,parents=False,exist_ok=False)
    h=Authority.create(p/"authority.sqlite",{"workshop":capacity})
    for edge in ("A","B"): h.enroll_edge(p/(edge+".sqlite"),edge)


def route(h,path,req):
    if path=="/v1/issue":
        fields(req,"pool edge units command");return h.issue(**req)
    if path in ("/v1/submit/A","/v1/submit/B"):
        fields(req,"event");return h.submit(path[-1],req["event"])
    if path=="/v1/authority-command":
        fields(req,"command");return h.command(**req)
    if path=="/v1/progress":
        fields(req,"grant");return h.progress(**req)
    if path=="/v1/pool":
        fields(req,"pool");return h.pool(**req)
    raise LookupError("unknown endpoint")


class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="PartitionPassLab"
    sys_version=""
    def setup(self):
        super().setup();self.connection.settimeout(3)
    def log_message(self,*args): pass  # no raw body or identifiers in access logs
    def reply(self,status,data):
        body=compact(data)
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Connection","close")
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        self.close_connection=True
        host=f"{LOOP}:{self.server.server_port}"
        if self.headers.get_all("Host",[])!=[host] or "Origin" in self.headers:
            return self.reply(403,{"error":"LOCAL_CLIENT_REQUIRED"})
        if self.headers.get_all("Content-Type",[])!=["application/json"] or "Transfer-Encoding" in self.headers:
            return self.reply(415,{"error":"JSON_LENGTH_FRAMING_REQUIRED"})
        lengths=self.headers.get_all("Content-Length",[])
        if len(lengths)!=1 or not re.fullmatch(r"(0|[1-9][0-9]{0,8})",lengths[0]):
            return self.reply(400,{"error":"BAD_LENGTH"})
        size=int(lengths[0])
        if size>MAX_BODY:return self.reply(413,{"error":"BODY_TOO_LARGE"})
        try:
            body=self.rfile.read(size)
            if len(body)!=size:return self.reply(400,{"error":"TRUNCATED_REQUEST"})
            result=route(self.server.authority,self.path,parse(body))
        except LookupError:
            return self.reply(404,{"error":"UNKNOWN_ENDPOINT"})
        except ValueError:
            return self.reply(400,{"error":"INVALID_REQUEST"})
        except (sqlite3.Error,RuntimeError):
            # A COMMIT may have succeeded even though the reply cannot confirm it.
            return self.reply(503,{"error":"STORAGE_UNCERTAIN"})
        # A local test subclass overrides this only at startup; no fault control endpoint.
        if not self.server.emit_reply(self.path,result):
            try:self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            return
        self.reply(200,result)


class Server(HTTPServer):
    def __init__(self,db,port):
        self.authority=Authority(db)
        super().__init__((LOOP,integer(port,0,65535)),Handler)
    def emit_reply(self,path,result): return True


def serve(db,port,server_cls=Server):
    with server_cls(db,port) as srv:
        print(compact({"ready":True,"port":srv.server_port}).decode(),flush=True)
        srv.serve_forever(poll_interval=.15)


class TransportError(Exception): pass


def post(port,path,request):
    """No DNS, proxies, redirects or retries; callers own retry semantics."""
    integer(port,1,65535)
    data=compact(request)
    if len(data)>MAX_BODY: raise ValueError("outbound body too large")
    c=http.client.HTTPConnection(LOOP,port,timeout=3)
    try:
        c.request("POST",path,body=data,headers={"Content-Type":"application/json"})
        resp=c.getresponse()
        data=resp.read(MAX_BODY+1)
        if resp.status!=200: raise TransportError("HTTP_"+str(resp.status))
        if len(data)>MAX_BODY: raise TransportError("UNEXPECTED_REPLY")
        try:return parse(data)
        except ValueError as exc:raise TransportError("UNEXPECTED_REPLY") from exc
    except (OSError,http.client.HTTPException) as exc:
        raise TransportError("NO_CONFIRMED_REPLY") from exc
    finally:c.close()


def sync(edge,port,grant,budget=64):
    """Explicit pump: one grant, one bounded batch, durable outbox stays intact."""
    ident(grant);integer(budget,1,256)
    local=edge.state(grant)
    if local.get("code")=="NOT_INSTALLED":return local
    if local["halted"]:return {"code":"HALTED"}
    try:
        remote=post(port,"/v1/progress",{"grant":grant})
        if (remote.get("id"),remote.get("pool"),remote.get("edge"),remote.get("units")) != (
                grant,local["pool"],edge.owner,local["units"]):
            return {"code":"HOLD","reason":"AUTHORITY_GRANT_MISMATCH"}
        prefix=remote.get("seq");integer(prefix,0,MAX_SEQ)
        def ahead(state):
            return prefix>state["seq"] or (remote.get("phase")=="SETTLED" and state["phase"]!="SEALED")
        if ahead(local):
            # Another client of this same desk can commit and sync while progress
            # is in flight. Recheck the intact desk once, never the remote claim.
            local=edge.state(grant)
            if local.get("code")=="NOT_INSTALLED" or ahead(local):
                return {"code":"HOLD","reason":"INCOMPATIBLE_PREFIX"}
            if local["halted"]:return {"code":"HALTED"}
            if (local["pool"],local["units"])!=(remote["pool"],remote["units"]):
                return {"code":"HOLD","reason":"AUTHORITY_GRANT_MISMATCH"}
        # Inclusive replay of the latest server-confirmed event verifies its stable
        # acknowledgement after an uncertain response. Budget counts NEW events.
        start=max(prefix,1)
        with edge.db() as db:
            rows=db.execute("SELECT wire FROM events WHERE grant_id=? AND seq>=? AND seq<=? ORDER BY seq LIMIT ?",
                            (grant,start,local["seq"],budget+int(prefix>0))).fetchall()
        boundary=min(local["seq"],prefix+budget)
        if len(rows)!=max(0,boundary-start+1):
            return {"code":"HOLD","reason":"OUTBOX_INCOMPLETE"}
        confirmed=prefix
        for offset,row in enumerate(rows):
            ev=json.loads(row[0])
            if ev.get("seq")!=start+offset:return {"code":"HOLD","reason":"OUTBOX_INCOMPLETE"}
            ack=post(port,"/v1/submit/"+edge.owner,{"event":ev})
            expected={"code":"APPLIED" if ev["kind"]=="SPEND" else "SETTLED",
                      "grant":grant,"edge":edge.owner,"seq":ev["seq"],"command":ev["command"]}
            if ev["kind"]=="CLOSE": expected["returned"]=ev["returned"]
            if ack!=expected:
                return {"code":"HOLD","reason":ack.get("code","UNRECOGNIZED_REPLY")}
            confirmed=ev["seq"]
        return {"code":"SYNCED" if confirmed==local["seq"] else "MORE",
                "confirmed":confirmed,"as_of_local_seq":local["seq"]}
    except TransportError:
        return {"code":"SYNC_UNCERTAIN","instruction":"Retry the same grant on the same intact databases."}


def edge_route(edge,port,cmd):
    op=cmd.get("op")
    if op=="install":
        fields(cmd,"op grant");return edge.install(cmd["grant"])
    if op=="spend":
        fields(cmd,"op grant units command");return edge.spend(cmd["grant"],cmd["units"],cmd["command"])
    if op=="seal":
        fields(cmd,"op grant command");return edge.seal(cmd["grant"],cmd["command"])
    if op=="sync":
        fields(cmd,"op grant budget");return sync(edge,port,cmd["grant"],cmd["budget"])
    if op=="state":
        fields(cmd,"op grant");return edge.state(cmd["grant"])
    if op=="command":
        fields(cmd,"op command");return edge.command(cmd["command"])
    if op=="export-event":
        fields(cmd,"op grant seq");ident(cmd["grant"]);integer(cmd["seq"],1,MAX_SEQ)
        with edge.db() as db:
            row=db.execute("SELECT wire FROM events WHERE grant_id=? AND seq=?",(cmd["grant"],cmd["seq"])).fetchone()
        return {"code":"EVENT","event":json.loads(row[0])} if row else {"code":"NOT_FOUND"}
    raise ValueError("unknown edge command")


def edge_stdio(db,port):
    integer(port,1,65535);edge=Edge(db)
    if edge.owner not in ("A","B"):raise ValueError("lab supports desks A and B only")
    print(compact({"ready":True,"edge":edge.owner}).decode(),flush=True)
    stream=sys.stdin.buffer
    while True:
        raw=stream.readline(MAX_BODY+2)
        if not raw:break
        if len(raw)>MAX_BODY+1 or not raw.endswith(b"\n"):
            while raw and not raw.endswith(b"\n"):raw=stream.readline(MAX_BODY+2)
            result={"error":"INVALID_LINE"}
        else:
            try:result=edge_route(edge,port,parse(raw[:-1]))
            except ValueError:result={"error":"INVALID_REQUEST"}
            except (sqlite3.Error,RuntimeError):result={"error":"STORAGE_UNCERTAIN"}
        print(compact(result).decode(),flush=True)


def main():
    p=argparse.ArgumentParser(description="Loopback only. Trusted local synthetic lab.")
    subs=p.add_subparsers(dest="mode",required=True)
    i=subs.add_parser("init");i.add_argument("directory");i.add_argument("--capacity",type=int,default=10)
    for name in ("serve","edge"):
        sp=subs.add_parser(name);sp.add_argument("db");sp.add_argument("--port",type=int,default=8765)
    args=p.parse_args()
    if args.mode=="init":init_lab(args.directory,args.capacity)
    elif args.mode=="serve":serve(args.db,args.port)
    else:edge_stdio(args.db,args.port)

if __name__=="__main__":main()
