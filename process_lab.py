"""Deterministic local process fixture; NOT an HTTP endpoint or a deployment."""
import json
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
from service import Server, serve, post, init_lab

HERE=Path(__file__).resolve().parent


class LoseCloseReply(Server):
    def __init__(self,*args):
        super().__init__(*args);self.lost=False
    def emit_reply(self,path,result):
        if not self.lost and path=="/v1/submit/B" and result.get("code")=="SETTLED":
            self.lost=True
            return False  # core has already returned after commit; discard network response
        return True


class Child:
    def __init__(self,*args):
        self.p=subprocess.Popen([sys.executable,"-B","-u",*map(str,args)],cwd=HERE,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        try:
            self.ready=self.read()
            if self.ready.get("ready") is not True:raise RuntimeError("child did not initialize")
        except BaseException:self.stop();raise
    def read(self):
        if not select.select([self.p.stdout],[],[],8)[0]:raise TimeoutError("child readiness or reply timeout")
        line=self.p.stdout.readline()
        if not line:raise RuntimeError("child exited: "+str(self.p.poll()))
        return json.loads(line)
    def send(self,d):
        self.p.stdin.write(json.dumps(d)+"\n");self.p.stdin.flush();return self.read()
    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:self.p.wait(timeout=4)
            except subprocess.TimeoutExpired:self.p.kill();self.p.wait(timeout=4)
        for fp in (self.p.stdin,self.p.stdout,self.p.stderr):fp.close()


class Lab:
    def __init__(self,folder,capacity=10,fault=False):
        self.root=Path(folder);init_lab(self.root,capacity);self.port=0;self.h=None;self.edges={}
        try:
            self.start_server(fault)
            for key in ("A","B"): self.start_edge(key)
        except BaseException:self.close();raise
    def start_server(self,fault=False):
        assert not self.h
        self.h=(Child("process_lab.py","fault-server",self.root/"authority.sqlite",self.port)
                if fault else Child("service.py","serve",self.root/"authority.sqlite","--port",self.port))
        self.port=self.h.ready["port"]
    def stop_server(self):
        if self.h:self.h.stop();self.h=None
    def start_edge(self,edge):
        if edge in self.edges:raise ValueError("edge already started")
        child=Child("service.py","edge",self.root/(edge+".sqlite"),"--port",self.port)
        self.edges[edge]=child
        if child.ready.get("edge")!=edge:raise RuntimeError("edge identity mismatch")
    def stop_edge(self,edge):
        if edge in self.edges:self.edges.pop(edge).stop()
    def edge(self,edge,op,**fields):return self.edges[edge].send({"op":op,**fields})
    def call(self,path,**fields):return post(self.port,"/v1/"+path,fields)
    def issue(self,edge,units,command):
        r=self.call("issue",pool="workshop",edge=edge,units=units,command=command)
        assert r["code"]=="ISSUED"
        g=r["grant"];assert self.edge(edge,"install",grant=g)["code"]=="INSTALLED"
        return g["grant"]
    def close(self):
        for e in list(self.edges):self.stop_edge(e)
        self.stop_server()


def example():
    if not __debug__:raise RuntimeError("run the synthetic harness without -O")
    with TemporaryDirectory() as tmp:
        lab=Lab(Path(tmp)/"demo")
        try:
            a=lab.issue("A",6,"iA");b=lab.issue("B",4,"iB");lab.stop_server()
            for i in range(6):assert lab.edge("A","spend",grant=a,units=1,command="a"+str(i))["code"]=="ACCEPTED"
            assert lab.edge("A","spend",grant=a,units=1,command="seventh")["code"]=="NO_LOCAL_RIGHTS"
            assert lab.edge("B","spend",grant=b,units=2,command="b-2")["code"]=="ACCEPTED"
            assert lab.edge("B","seal",grant=b,command="b-close")["returned"]==2
            assert lab.edge("B","sync",grant=b,budget=64)["code"]=="SYNC_UNCERTAIN"
            print("Coordinator stopped: A accepted six, refused a seventh; B spent two and sealed.")
            lab.stop_edge("B");lab.start_edge("B");lab.start_server(fault=True)
            z=lab.edge("B","export-event",grant=b,seq=2)["event"]
            gap=lab.call("submit/B",event=z)
            assert gap=={"code":"GAP","expected":1}
            assert lab.call("pool",pool="workshop")["free"]==0
            print("B restarted with its outbox. Delivering close first returned GAP(1); no capacity released.")
            first=lab.edge("B","sync",grant=b,budget=64)
            assert first["code"]=="SYNC_UNCERTAIN";assert lab.call("pool",pool="workshop")["free"]==2
            lab.stop_edge("B");lab.start_edge("B")
            assert lab.edge("B","sync",grant=b,budget=64)["code"]=="SYNCED"
            assert lab.call("pool",pool="workshop")["free"]==2
            print("Close committed, then its actual HTTP reply was dropped. Retry kept free at two.")
            c=lab.issue("A",2,"iC")
            assert lab.edge("A","spend",grant=c,units=2,command="a-last")["code"]=="ACCEPTED"
            for grant,cmd in [(a,"a-close"),(c,"a2-close")]:
                assert lab.edge("A","seal",grant=grant,command=cmd)["code"]=="SEALED"
                for _ in range(20):
                    r=lab.edge("A","sync",grant=grant,budget=2)
                    if r["code"]=="SYNCED":break
                    assert r["code"]=="MORE"
                else:raise AssertionError("sync did not converge")
            used=sum(lab.call("progress",grant=g)["used"] for g in [a,b,c])
            free=lab.call("pool",pool="workshop")["free"]
            assert used==10 and free==0
            print("After regrant and sync: accepted/confirmed = 10, coordinator free = 0.")
        finally:lab.close()

if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="fault-server":
        serve(sys.argv[2],int(sys.argv[3]),LoseCloseReply)
    elif len(sys.argv)==1:example()
    else:raise SystemExit("Usage: python3 -B process_lab.py")
