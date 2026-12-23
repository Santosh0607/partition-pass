"""Run the documented ten-place trace in a fresh temp folder. No persistent service."""
from pathlib import Path
from tempfile import TemporaryDirectory
from partition_pass import Authority

def scenario(folder):
    p=Path(folder)
    h=Authority.create(p/"coordinator.sqlite", {"workshop":10})
    a=h.enroll_edge(p/"A.sqlite","A"); b=h.enroll_edge(p/"B.sqlite","B")
    ga=h.issue("workshop","A",6,"issue-A")["grant"]; gb=h.issue("workshop","B",4,"issue-B")["grant"]
    a.install(ga); b.install(gb)
    for i in range(6): assert a.spend(ga["grant"],1,f"A-{i}")["code"]=="ACCEPTED"
    assert a.spend(ga["grant"],1,"A-7")["code"]=="NO_LOCAL_RIGHTS"
    assert b.spend(gb["grant"],2,"B-2")["code"]=="ACCEPTED"
    assert b.seal(gb["grant"],"B-close")["returned"]==2
    print("Offline: A admitted 6 and refused its seventh. B admitted 2; coordinator free =",
          h.pool("workshop")["free"])
    spend,seal=b.events(gb["grant"])
    print("Close delivered early:",h.submit("B",seal))
    h.submit("B",spend); original=h.submit("B",seal)  # pretend this reply was lost
    assert h.submit("B",seal)==original and h.pool("workshop")["free"]==2
    g2=h.issue("workshop","A",2,"reissue")["grant"]
    assert h.issue("workshop","A",2,"reissue")["grant"]==g2; a.install(g2)
    assert a.spend(g2["grant"],2,"A-8")["code"]=="ACCEPTED"
    for g in (ga,g2):
        a.seal(g["grant"],"close-"+g["grant"])
        for e in a.events(g["grant"]): h.submit("A",e)
    used=sum(h.progress(g["grant"])["used"] for g in (ga,gb,g2))
    print("After sync: coordinator confirmed spend =",used,"; free =",h.pool("workshop")["free"])
    assert used==10 and h.pool("workshop")["free"]==0

if __name__=="__main__":
    with TemporaryDirectory() as d: scenario(d)
