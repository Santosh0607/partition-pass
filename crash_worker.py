"""Mutation fault driver. Local lab ONLY. Exit before or after a commit with no response."""
from contextlib import contextmanager
import json
import os
import sys
from partition_pass import Authority, Edge, Owner

phase, role, path, method, args = sys.argv[1:]
owner = (Authority if role=="authority" else Edge)(path)
normal_db=Owner.db

@contextmanager
def interrupted(self,write=False):
    with normal_db(self,write) as connection:
        yield connection
        if write and phase=="before": os._exit(73)
    if write and phase=="after": os._exit(74)

Owner.db=interrupted
getattr(owner, method)(*json.loads(args))
raise RuntimeError("no injected boundary reached")
