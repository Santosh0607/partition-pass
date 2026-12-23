"""Partition Pass: local escrow reference model, no network or user identity data."""
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import contextmanager, closing
from uuid import uuid4

MAX = 2**31 - 1
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}\Z")
SCHEMA = 1


def ident(value):
    if type(value) is not str or not ID.fullmatch(value):
        raise ValueError("invalid opaque identifier")
    return value


def integer(value, low, high=MAX):
    # SQLite STRICT may coerce text and bool. Reject those at the wire boundary.
    if type(value) is not int or not low <= value <= high:
        raise ValueError("integer outside protocol domain")
    return value


def fields(value, names):
    if type(value) is not dict or set(value) != set(names.split()):
        raise ValueError("exact v1 envelope fields required")


def canon(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def out(code, **terms):
    return {"code": code, **terms}


def envelope(doc):
    fields(doc, "version lineage pool edge grant units")
    integer(doc["version"], SCHEMA, SCHEMA)
    for k in ("lineage","pool","edge","grant"):
        ident(doc[k])
    integer(doc["units"], 1)


def event_shape(e):
    if type(e) is not dict or e.get("kind") not in ("SPEND", "CLOSE"):
        raise ValueError("event kind is not SPEND or CLOSE")
    spend = e["kind"] == "SPEND"
    fields(e, "version lineage pool edge grant seq command kind " + ("units" if spend else "spent returned"))
    integer(e["version"], SCHEMA, SCHEMA)
    for k in ("lineage","pool","edge","grant","command"):
        ident(e[k])
    integer(e["seq"], 1, MAX + (not spend))
    if spend:
        integer(e["units"], 1)
    else:
        integer(e["spent"], 0)
        integer(e["returned"], 0)


META = """
CREATE TABLE metadata (singleton INTEGER PRIMARY KEY NOT NULL CHECK(singleton=1),
  version INTEGER NOT NULL CHECK(version=1), role TEXT NOT NULL CHECK(role IN ('edge','authority')),
  lineage TEXT NOT NULL, owner TEXT NOT NULL) STRICT;
CREATE TABLE command (id TEXT PRIMARY KEY NOT NULL, request TEXT NOT NULL, result TEXT NOT NULL) STRICT;
CREATE TABLE journal (step INTEGER PRIMARY KEY NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL) STRICT;
"""
AUTH_SCHEMA = f"""
CREATE TABLE pool (id TEXT PRIMARY KEY NOT NULL, capacity INTEGER NOT NULL CHECK(capacity BETWEEN 0 AND {MAX}),
  free INTEGER NOT NULL CHECK(free BETWEEN 0 AND capacity)) STRICT;
CREATE TABLE edge_id (id TEXT PRIMARY KEY NOT NULL) STRICT;
CREATE TABLE grants (id TEXT PRIMARY KEY NOT NULL, pool TEXT NOT NULL REFERENCES pool(id),
  edge TEXT NOT NULL REFERENCES edge_id(id), units INTEGER NOT NULL CHECK(units BETWEEN 1 AND {MAX}),
  used INTEGER NOT NULL DEFAULT 0 CHECK(used BETWEEN 0 AND units), seq INTEGER NOT NULL DEFAULT 0,
  phase TEXT NOT NULL DEFAULT 'OPEN' CHECK(phase IN ('OPEN','SETTLED')),
  returned INTEGER NOT NULL DEFAULT 0 CHECK(returned BETWEEN 0 AND units),
  CHECK ((phase='OPEN' AND seq BETWEEN 0 AND units AND returned=0 AND seq<=used)
    OR (phase='SETTLED' AND seq BETWEEN 1 AND units+1 AND seq-1<=used AND returned=units-used))) STRICT;
"""
EDGE_SCHEMA = f"""
CREATE TABLE pool (id TEXT PRIMARY KEY NOT NULL) STRICT;
CREATE TABLE grants (id TEXT PRIMARY KEY NOT NULL, pool TEXT NOT NULL REFERENCES pool(id),
  edge TEXT NOT NULL, units INTEGER NOT NULL CHECK(units BETWEEN 1 AND {MAX}),
  used INTEGER NOT NULL DEFAULT 0 CHECK(used BETWEEN 0 AND units), seq INTEGER NOT NULL DEFAULT 0,
  phase TEXT NOT NULL DEFAULT 'OPEN' CHECK(phase IN ('OPEN','SEALED')), close_cmd TEXT,
  halted INTEGER NOT NULL DEFAULT 0 CHECK(halted IN (0,1)),
  CHECK ((phase='OPEN' AND close_cmd IS NULL AND seq BETWEEN 0 AND units AND seq<=used)
    OR (phase='SEALED' AND close_cmd IS NOT NULL AND seq BETWEEN 1 AND units+1 AND seq-1<=used))) STRICT;
"""
EVENT_SCHEMA = f"""
CREATE TABLE events (grant_id TEXT NOT NULL REFERENCES grants(id), seq INTEGER NOT NULL,
  edge TEXT NOT NULL, command TEXT NOT NULL, kind TEXT NOT NULL, units INTEGER, spent INTEGER, returned INTEGER,
  wire TEXT NOT NULL, result TEXT NOT NULL,
  CHECK ((kind='SPEND' AND units IS NOT NULL AND units BETWEEN 1 AND {MAX}
               AND spent IS NULL AND returned IS NULL AND seq BETWEEN 1 AND {MAX})
      OR (kind='CLOSE' AND units IS NULL AND spent IS NOT NULL AND spent BETWEEN 0 AND {MAX}
               AND returned IS NOT NULL AND returned BETWEEN 0 AND {MAX} AND seq BETWEEN 1 AND {MAX+1})),
  PRIMARY KEY(grant_id, seq), UNIQUE(edge, command)) STRICT;
"""


def connect(path):
    # mode=rw refuses a missing file; never silently restore a writer identity.
    c = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=rw", uri=True,
                        isolation_level=None, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA synchronous=FULL")
    return c


def initialize(path, role, lineage, owner, pools):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    # A failed provisioning attempt stays failed; never replace an existing DB.
    with closing(connect(path)) as c:
        if c.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
            raise RuntimeError("WAL unavailable")
        schema = AUTH_SCHEMA if role == "authority" else EDGE_SCHEMA
        c.executescript("BEGIN IMMEDIATE;\n" + META + schema + EVENT_SCHEMA)
        c.execute("INSERT INTO metadata VALUES (1,1,?,?,?)",(role,lineage,owner))
        if role == "authority":
            c.executemany("INSERT INTO pool VALUES (?,?,?)",[(p,k,k) for p,k in pools.items()])
        else:
            c.executemany("INSERT INTO pool VALUES (?)", [(p,) for p in pools])
        c.commit()


def one(c, sql, args=()):
    return c.execute(sql,args).fetchone()


def note(c, kind, data):
    c.execute("INSERT INTO journal(kind,data) VALUES (?,?)",(kind,canon(data)))


def save_event(c, e, result):
    c.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
      (e["grant"],e["seq"],e["edge"],e["command"],e["kind"],e.get("units"),
       e.get("spent"),e.get("returned"),canon(e),canon(result)))


def ack(e, code):
    return out(code, grant=e["grant"], edge=e["edge"], seq=e["seq"], command=e["command"])


class Owner:
    role = None

    def __init__(self, path):
        self.path = Path(path).resolve()
        with closing(connect(self.path)) as c:
            m = one(c, "SELECT * FROM metadata WHERE singleton=1")
            if not m or m["version"] != SCHEMA or m["role"] != self.role:
                raise ValueError("not a compatible "+self.role+" database")
            self.lineage, self.owner = m["lineage"], m["owner"]

    @contextmanager
    def db(self, write=False):
        with closing(connect(self.path)) as c:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            m = one(c,"SELECT * FROM metadata WHERE singleton=1")
            if not m or (m["version"],m["role"],m["lineage"],m["owner"]) != (1,self.role,self.lineage,self.owner):
                raise RuntimeError("writer identity changed; stop")
            try:
                yield c
            except BaseException:
                c.rollback()
                raise
            # No reply is visible to the caller until after this commit.
            # On ambiguous SQLite I/O failure the connection is discarded, never guessed.
            c.commit()

    def command(self, command):
        ident(command)
        with self.db() as c:
            r = one(c,"SELECT result FROM command WHERE id=?",(command,))
            return json.loads(r[0]) if r else out("NOT_FOUND")

    def run(self, command, request, action):
        """One command namespace per single-owner DB, spanning pools/grants/kinds."""
        ident(command)
        request = {**request,"lineage":self.lineage,"owner":self.owner,"version":1}
        encoded = canon(request)
        with self.db(True) as c:
            prior = one(c,"SELECT request,result FROM command WHERE id=?",(command,))
            if prior:
                return json.loads(prior["result"]) if prior["request"]==encoded else out("ID_CONFLICT")
            result, sticky = action(c)
            if sticky:
                c.execute("INSERT INTO command VALUES (?,?,?)",(command,encoded,canon(result)))
                note(c,request["kind"],{"command":command,"result":result})
            return result


class Authority(Owner):
    role = "authority"

    @classmethod
    def create(cls, path, pools):
        if type(pools) is not dict or not pools:
            raise ValueError("provide one or more distinct pool names")
        for p,k in pools.items(): ident(p); integer(k,0)
        initialize(path,"authority",uuid4().hex,"COORDINATOR",pools)
        return cls(path)

    def enroll_edge(self, path, edge):
        """Explicit one-time lab enrollment; failed local creation strands this identity."""
        ident(edge)
        if Path(path).exists(): raise FileExistsError(path)
        with self.db(True) as c:
            if one(c,"SELECT 1 FROM edge_id WHERE id=?",(edge,)):
                raise ValueError("identity already enrolled; no recovery by reenrollment")
            c.execute("INSERT INTO edge_id VALUES (?)",(edge,))
            note(c,"ENROLL",{"edge":edge})
            pools = [r[0] for r in c.execute("SELECT id FROM pool")]
        initialize(path,"edge",self.lineage,edge,pools)
        return Edge(path)

    def pool(self, pool):
        ident(pool)
        with self.db() as c:
            p = one(c,"SELECT * FROM pool WHERE id=?",(pool,))
            return dict(p) if p else out("NOT_FOUND")

    def progress(self, grant):
        ident(grant)
        with self.db() as c:
            g = one(c,"SELECT * FROM grants WHERE id=?",(grant,))
            if not g: return out("NOT_FOUND")
            return {**dict(g),"next":g["seq"]+1 if g["phase"]=="OPEN" else None}

    def issue(self,pool,edge,units,command):
        ident(pool); ident(edge); integer(units,1)
        def apply(c):
            p=one(c,"SELECT * FROM pool WHERE id=?",(pool,))
            if not p or not one(c,"SELECT 1 FROM edge_id WHERE id=?",(edge,)):
                return out("UNKNOWN_TARGET"),False
            if units>p["free"]: return out("NO_FREE_RIGHTS"),True
            g={"version":1,"lineage":self.lineage,"pool":pool,"edge":edge,"grant":uuid4().hex,"units":units}
            c.execute("UPDATE pool SET free=free-? WHERE id=?",(units,pool))
            c.execute("INSERT INTO grants(id,pool,edge,units) VALUES (?,?,?,?)",(g["grant"],pool,edge,units))
            return out("ISSUED",grant=g),True
        return self.run(command,{"kind":"ISSUE","pool":pool,"edge":edge,"units":units},apply)

    def submit(self, caller_edge, event):
        e=dict(event) if type(event) is dict else event
        ident(caller_edge); event_shape(e)
        if e["edge"]!=caller_edge or e["lineage"]!=self.lineage: return out("WRONG_OWNER")
        with self.db(True) as c:
            g=one(c,"SELECT * FROM grants WHERE id=?",(e["grant"],))
            if not g: return out("NOT_FOUND")
            if (g["pool"],g["edge"]) != (e["pool"],caller_edge): return out("WRONG_OWNER")
            prior=one(c,"SELECT wire,result FROM events WHERE grant_id=? AND seq=?",(g["id"],e["seq"]))
            if prior:
                return json.loads(prior["result"]) if canon(e)==prior["wire"] else out("SEQ_CONFLICT")
            if one(c,"SELECT 1 FROM events WHERE edge=? AND command=?",(caller_edge,e["command"])):
                return out("ORIGIN_CONFLICT")
            if g["phase"]=="SETTLED": return out("GRANT_SETTLED")
            spend=e["kind"]=="SPEND"
            if e["seq"]>g["units"]+int(not spend): return out("INVALID_EVENT")
            if e["seq"]!=g["seq"]+1: return out("GAP",expected=g["seq"]+1)
            if spend:
                if e["units"]>g["units"]-g["used"]: return out("INVALID_EVENT")
                c.execute("UPDATE grants SET used=used+?,seq=? WHERE id=?",(e["units"],e["seq"],g["id"]))
                result=ack(e,"APPLIED")
            else:
                if e["spent"]!=g["used"] or e["returned"]!=g["units"]-g["used"]: return out("INVALID_EVENT")
                c.execute("UPDATE grants SET phase='SETTLED',seq=?,returned=? WHERE id=?",(e["seq"],e["returned"],g["id"]))
                c.execute("UPDATE pool SET free=free+? WHERE id=?",(e["returned"],g["pool"]))
                result={**ack(e,"SETTLED"),"returned":e["returned"]}
            save_event(c,e,result)
            note(c,"APPLY_"+e["kind"],result)
            return result


class Edge(Owner):
    role = "edge"

    def install(self, doc):
        envelope(doc)
        if (doc["lineage"],doc["edge"]) != (self.lineage,self.owner): return out("WRONG_OWNER")
        with self.db(True) as c:
            g=one(c,"SELECT * FROM grants WHERE id=?",(doc["grant"],))
            if g and (g["pool"],g["units"]) != (doc["pool"],doc["units"]):
                c.execute("UPDATE grants SET halted=1 WHERE id=?",(g["id"],))
                note(c,"INSTALL_CONFLICT",{"grant":g["id"]})
                return out("INSTALL_CONFLICT")
            if not one(c,"SELECT 1 FROM pool WHERE id=?",(doc["pool"],)): return out("UNKNOWN_POOL")
            if g and g["halted"]: return out("HALTED")
            if not g:
                c.execute("INSERT INTO grants(id,pool,edge,units) VALUES (?,?,?,?)",
                    (doc["grant"],doc["pool"],self.owner,doc["units"]))
                note(c,"INSTALL",doc)
            return out("INSTALLED",grant=doc["grant"])

    def events(self,grant):
        ident(grant)
        with self.db() as c:
            return [json.loads(r[0]) for r in c.execute("SELECT wire FROM events WHERE grant_id=? ORDER BY seq",(grant,))]

    def state(self, grant):
        ident(grant)
        with self.db() as c:
            g=one(c,"SELECT * FROM grants WHERE id=?",(grant,))
            return dict(g) if g else out("NOT_INSTALLED")

    def spend(self,grant,units,command):
        integer(units,1)
        return self._change(grant,command,units)

    def seal(self,grant,command):
        return self._change(grant,command,None)

    def _change(self,grant,command,units):
        ident(grant)
        kind="CLOSE" if units is None else "SPEND"
        def apply(c):
            g=one(c,"SELECT * FROM grants WHERE id=?",(grant,))
            if not g: return out("NOT_INSTALLED"),False
            # Owner.run already replayed/conflict-checked any existing command.
            # For a new command, an amount exceeding the immutable grant limit
            # is malformed, not a sticky denial for insufficient remaining rights.
            if units is not None: integer(units, 1, g["units"])
            if g["halted"]: return out("HALTED"),False
            if g["phase"]=="SEALED":
                if units is None: return out("ALREADY_SEALED",close_command=g["close_cmd"]),True
                return out("GRANT_SEALED"),True
            if units is not None and units>g["units"]-g["used"]: return out("NO_LOCAL_RIGHTS"),True
            seq=g["seq"]+1
            e={"version":1,"lineage":self.lineage,"pool":g["pool"],"edge":self.owner,
               "grant":grant,"seq":seq,"command":command,"kind":kind}
            if units is not None:
                e["units"]=units
                c.execute("UPDATE grants SET used=used+?,seq=? WHERE id=?",(units,seq,grant))
                result={**ack(e,"ACCEPTED"),"units":units}
            else:
                e.update(spent=g["used"],returned=g["units"]-g["used"])
                c.execute("UPDATE grants SET phase='SEALED',seq=?,close_cmd=? WHERE id=?",(seq,command,grant))
                result={**ack(e,"SEALED"),"spent":e["spent"],"returned":e["returned"]}
            save_event(c,e,result)
            return result,True
        return self.run(command,{"kind":kind,"grant":grant,**({"units":units} if units is not None else {})},apply)
