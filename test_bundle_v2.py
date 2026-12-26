"""Compatibility of the unchanged legacy entry points on an intact synthetic desk."""
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from partition_pass import Authority, Edge
from bundle_v2 import BundleEdgeV2


class V2Boundary(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory(); self.addCleanup(t.cleanup)
        home = Path(t.name); self.path = home / 'a'
        self.h = Authority.create(home/'h', {'hall': 8, 'workshop': 8})
        self.old = self.h.enroll_edge(self.path, 'A')
        self.legs = []
        for name in ('hall', 'workshop'):
            g = self.h.issue(name,'A',6,'i-'+name)['grant']
            self.old.install(g)
            self.legs.append((g['grant'],1))

    def test_mixed_unchanged_success_denial_replay_and_refusal(self):
        a, b = [g for g,n in self.legs]
        original = self.old.spend(a, 1, 'ordinary')
        expected = {'code':'ACCEPTED', 'grant':a, 'edge':'A','seq':1, 'command':'ordinary','units':1}
        self.assertEqual(original, expected)
        api = BundleEdgeV2(self.path)
        accepted = api.spend_bundle(self.legs, 'booking')
        self.assertEqual(accepted['code'], 'BUNDLE_ACCEPTED')
        legacy = Edge(self.path)
        self.assertEqual(legacy.command('ordinary'), original)
        self.assertEqual(legacy.spend(a,1,'ordinary'), original)
        self.assertEqual(legacy.spend(a,2,'ordinary'), {'code':'ID_CONFLICT'})
        denial = legacy.spend(a,6,'no-rights')
        self.assertEqual(denial['code'], 'NO_LOCAL_RIGHTS')
        self.assertEqual(legacy.command('no-rights'), denial)
        denied = api.spend_bundle([(a,6),(b,6)], 'rejected')
        self.assertEqual(denied['code'],'BUNDLE_DENIED')
        self.assertEqual(api.lookup_bundle('rejected')['local_receipt'], denied)
        for k in ['booking','rejected'] + [leg['command'] for leg in accepted['legs']]:
            for r in (legacy.command(k), legacy.spend(a,1,k), legacy.seal(b,k)):
                self.assertEqual(r, {'code':'ID_CONFLICT'})
        self.assertEqual(legacy.command('absent'),{'code':'NOT_FOUND'})
        self.assertEqual([legacy.state(g)['used'] for g in (a,b)], [2,1])

    def test_unknown_receipt_version_refused_in_read_and_replay(self):
        self.corrupt('version')

    def test_boolean_nested_version_refused_in_read_and_replay(self):
        self.corrupt('nested-bool')

    def test_float_nested_version_refused_in_read_and_replay(self):
        self.corrupt('nested-float')

    def test_unknown_receipt_kind_refused_in_read_and_replay(self):
        self.corrupt('kind')

    def test_invalid_accepted_shape_refused_in_read_and_replay(self):
        self.corrupt('shape')

    def corrupt(self, how):
        api = BundleEdgeV2(self.path)
        api.spend_bundle(self.legs,'book')
        with closing(sqlite3.connect(self.path)) as db:
            record = json.loads(db.execute("select request from command where id='book'").fetchone()[0])
            if how == 'version': record['api_version'] = 99
            elif how == 'nested-bool': record['request']['version'] = True
            elif how == 'nested-float': record['request']['version'] = 1.0
            elif how == 'kind': record['receipt']['code'] = 'UNKNOWN_OUTCOME'
            else: record['receipt']['legs'][0]['units'] = 999
            db.execute("update command set request=? where id='book'", (json.dumps(record),)); db.commit()
        for read in [lambda: api.lookup_bundle('book'),lambda: api.spend_bundle(self.legs,'book')]:
            with self.assertRaisesRegex(RuntimeError, 'stop'):
                read()
        self.assertEqual(self.old.command('book'), {'code':'ID_CONFLICT'})
        self.assertEqual([self.old.state(g)['used'] for g,n in self.legs], [1,1])

    def test_same_key_on_separate_desks_is_not_globally_unique(self):
        path_b = self.path.with_name('b')
        b = self.h.enroll_edge(path_b, 'B')
        legs_b = []
        for name in ('hall','workshop'):
            g = self.h.issue(name,'B',2,'bi-'+name)['grant']
            b.install(g); legs_b.append((g['grant'],1))
        for path, legs in ((self.path,self.legs),(path_b,legs_b)):
            api = BundleEdgeV2(path)
            self.assertEqual(api.spend_bundle(legs,'same')['code'],'BUNDLE_ACCEPTED')
            self.assertEqual(api.lookup_bundle('same')['coordinator'],'NOT_CHECKED')
            self.assertEqual([self.h.progress(g)['used'] for g,n in legs],[0,0])


if __name__ == '__main__':
    unittest.main()
