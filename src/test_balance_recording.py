"""Regression for the pause policy against isolated Redis (no production keys).

Run from src with the server test Redis configuration. The test mocks the
Redis policy key and Lua update to verify eligibility without touching live data.
"""
import json
import sys
import types
import unittest
from unittest.mock import patch

class FakeRedis:
    def __init__(self):
        self.data={}
        self.clock=10
    def get(self,key):return self.data.get(key)
    def time(self):return (self.clock,0)
    def set(self,key,value,nx=False,ex=None):
        if not nx or key not in self.data:self.data[key]=value
    def register_script(self,source):
        def change(keys,args):
            key=keys[0];state=json.loads(self.data.get(key,'{"paused":false,"cutoff":0,"changedAt":0}'))
            paused=args[0]=='1'
            if state['paused']!=paused:
                state.update(paused=paused,cutoff=self.clock,changedAt=self.clock)
                self.data[key]=json.dumps(state)
            return json.dumps(state)
        return change

class PauseTest(unittest.TestCase):
    def test_pause_resume(self):
        fake=FakeRedis()
        with patch.dict(sys.modules,{'utils':types.SimpleNamespace(r=fake)}):
            import importlib.util
            from pathlib import Path
            spec=importlib.util.spec_from_file_location('policy_under_test',Path(__file__).with_name('balance_recording.py'))
            policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
            self.assertTrue(policy.match_accepting('before'))
            fake.clock=20
            self.assertTrue(policy.set_paused(True)['paused'])
            self.assertFalse(policy.match_accepting('before'))
            self.assertFalse(policy.match_accepting('during'))
            fake.clock=21
            self.assertEqual(policy.set_paused(True)['cutoff'],20)
            fake.clock=30
            self.assertFalse(policy.set_paused(False)['paused'])
            self.assertFalse(policy.match_accepting('during'))
            self.assertFalse(policy.match_accepting('before'))
            self.assertTrue(policy.match_accepting('after'))
            self.assertTrue(policy.accepting(30))
            self.assertFalse(policy.accepting(29))
            # Policy changes never touch preexisting completed outbox data.
            fake.data['outbox']='saved'
            fake.clock=40;policy.set_paused(True)
            self.assertEqual(fake.data['outbox'],'saved')

if __name__=='__main__':unittest.main()
