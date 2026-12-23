#!/usr/bin/env python3
"""Independent synthetic probe for the original private CLI. Linux, loopback only; no outside source imports."""
import http.client, json, os, select, socket, subprocess, sys, tempfile
from pathlib import Path

def check(actual, expected, label):
    if actual!=expected: raise AssertionError(f"{label}: got {actual!r} expected {expected!r}")
    checks.append({"check":label,"result":"passed"})
def encode(o):return json.dumps(o,ensure_ascii=True,separators=(',',':')).encode()
def child(root,*args):
    process=subprocess.Popen([sys.executable,'-B','-u',str(root/'service.py'),*map(str,args)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if not select.select([process.stdout],[],[],8)[0]: raise RuntimeError("readiness timeout")
    r=json.loads(process.stdout.readline()); assert r['ready'] is True
    return process,r
def stop(proc):
    if proc.poll() is None: proc.terminate()
    try: proc.wait(4)
    except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    for s in (proc.stdin,proc.stdout,proc.stderr):s.close()
def rc(port,route,data):
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=4)
    try:
        conn.request('POST','/v1/'+route,body=data,headers={'Content-Type':'application/json'})
        r=conn.getresponse();return r.status,json.loads(r.read(8192))
    finally:conn.close()
def edge(proc,obj=None,raw=None):
    proc.stdin.write((encode(obj) if raw is None else raw)+b'\n');proc.stdin.flush()
    if not select.select([proc.stdout],[],[],8)[0]:raise RuntimeError("edge reply timeout")
    return json.loads(proc.stdout.readline())
def listeners(pid,p):
    # Filter Linux socket inventory to descriptor in this freshly launched test process and exact port.
    fds=Path('/proc',str(pid),'fd'); handles=set()
    for fd in fds.iterdir():
        try: target=os.readlink(fd)
        except FileNotFoundError:continue
        if target.startswith('socket:['): handles.add(target[8:-1])
    found=[]
    for record in Path('/proc',str(pid),'net','tcp').read_text().splitlines()[1:]:
        fields=record.split();addr,n=fields[1].split(':')
        if fields[9] in handles and fields[3]=='0A' and int(n,16)==p:
            found.append(socket.inet_ntoa(bytes.fromhex(addr)[::-1]))
    return found

checks=[]
with tempfile.TemporaryDirectory(prefix='pp-net-probe-') as tmp:
    root=Path(sys.argv[1]).resolve();db=Path(tmp)/'fixed';children=[]
    subprocess.run([sys.executable,'-B',str(root/'service.py'),'init',str(db),'--capacity','3'],check=True)
    try:
        coord,header=child(root,'serve',db/'authority.sqlite','--port','0');children.append(coord);port=header['port']
        a,h=child(root,'edge',db/'A.sqlite','--port',port);children.append(a)
        b,h=child(root,'edge',db/'B.sqlite','--port',port);children.append(b)
        check(len({x.pid for x in children}),3,'three distinct live processes')
        check(len({(db/x).stat().st_ino for x in ['authority.sqlite','A.sqlite','B.sqlite']}),3,'three distinct database files')
        check(listeners(coord.pid,port),['127.0.0.1'],'kernel reports test coordinator listens only on IPv4 loopback at its port')
        def req(route,obj):status,result=rc(port,route,encode(obj));assert status==200;return result
        def f():return req('pool',{'pool':'workshop'})['free']
        issue={'pool':'workshop','edge':'A','units':3,'command':'g'}
        body=encode(issue);limit=4096
        check(rc(port,'issue',body.ljust(limit+1,b' '))[0],413,'HTTP 4097-byte otherwise valid request rejected')
        check(f(),3,'rejected large request left all three rights free')
        check(rc(port,'issue',b'{"pool":"workshop","edge":"A","units":true,"command":"g"}')[0],400,'boolean quantity refused instead of coerced')
        check(req('authority-command',{'command':'g'})['code'],'NOT_FOUND','malformed command stored no receipt')
        code,result=rc(port,'issue',body.ljust(limit,b' '));check((code,result['code']),(200,'ISSUED'),'4096-byte body accepted with original command ID')
        doc=result['grant'];gid=doc['grant'];check(f(),0,'successful issue debits exactly once')
        check(req('issue',issue),result,'issue replay stable including grant identity')
        check(edge(a,{'op':'install','grant':doc})['code'],'INSTALLED','install in independent A process')
        bline=encode({'op':'command','command':'no-such'})
        check(edge(a,raw=bline.ljust(limit+1,b' ')),{'error':'INVALID_LINE'},'stdio 4097-byte payload rejected with one response')
        check(edge(a,raw=bline.ljust(limit,b' ')),{'code':'NOT_FOUND'},'next 4096-byte stdio payload accepted')
        note={'op':'spend','grant':gid,'command':'x','units':1}
        x=edge(a,note);check(x['code'],'ACCEPTED','first local spend accepted')
        y=edge(a,{**note,'command':'y'});check(y['seq'],2,'second distinct one-unit spend recorded')
        z=edge(a,{'op':'seal','grant':gid,'command':'z'});check(z['returned'],1,'one unit sealed for later return')
        ev=[edge(a,{'op':'export-event','grant':gid,'seq':n})['event'] for n in [1,2,3]]
        submit=lambda i:req('submit/A',{'event':ev[i]})
        check(submit(2),{'code':'GAP','expected':1},'out-of-order close reports expected event one')
        check(f(),0,'no refund on early close')
        one=submit(0);check(one['code'],'APPLIED','first authority confirmation')
        check(submit(2),{'code':'GAP','expected':2},'close still refuses incomplete prefix two')
        check(submit(0),one,'SPEND duplicate receives immutable first ACK')
        check(submit(1)['code'],'APPLIED','second equal quantity with new command is not deduplicated')
        terminal=submit(2);check(terminal['returned'],1,'completed prefix releases exactly one right')
        check((f(),req('progress',{'grant':gid})['used']),(1,2),'reconciled balance and verified spend')
        stop(coord);children.remove(coord)
        coord,h=child(root,'serve',db/'authority.sqlite','--port',port);children.append(coord)
        check(submit(0),one,'old SPEND ACK stable after settlement and restart')
        check(submit(2),terminal,'terminal ACK stable after restart')
        check(f(),1,'duplicate close did not re-credit')
        print(json.dumps({'status':'PASS','probe':checks,'count':len(checks),'transport':'HTTP 127.0.0.1 + two stdio edge workers','kernel_listener':listeners(coord.pid,port),'final':{'free':f(),'confirmed':req('progress',{'grant':gid})['used'],'capacity':3}},indent=2))
    finally:
        for process in children:stop(process)
