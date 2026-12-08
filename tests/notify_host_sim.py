"""Actual main.py + actual outbox, using the existing board simulation."""
import calendar, importlib.util, pathlib, sys, types
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[1]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    assert spec is not None and spec.loader is not None
    m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
h=load('host_sim',ROOT/'tests/host_sim.py')
n=load('docknotify',ROOT/'docknotify.py')
n.open=h.fake_open
n.os=types.SimpleNamespace(stat=h.history_stat,rename=h.history_rename)
n.time=types.SimpleNamespace(time=h.utime.time,gmtime=h.utime.gmtime,mktime=calendar.timegm)
class Worker:
    def __init__(self,config): self.sent=[]; self.result=None
    def submit(self,payload,delivery,timestamp):
        self.sent.append((payload,delivery,timestamp)); self.result=True
    def poll(self): result=self.result; self.result=None; return result
n.HttpsWorker=Worker
sys.modules['docknotify']=n
config=types.ModuleType('NOTIFY_CONFIG'); config.NOTIFY={}
sys.modules['NOTIFY_CONFIG']=config
h.main()
g=h.MAIN_G['g']
assert g.get('dock_notify') is not None, 'main loop has not enabled dock notifications'
notify=g['dock_notify']
rows=[]
for name in ('./dock-history.previous.jsonl','./dock-history.jsonl'):
    for line in h.written.get(name,'').splitlines():
        if line.strip():
            rows.append(__import__('json').loads(line))
expected=set(); before=None
for r in sorted((r for r in rows if r['event'] in ('up','down')),key=lambda r:(r['run'],r['ms'])):
    if (r['event']=='up' and before!='up') or (r['event']=='down' and before=='up'):
        expected.add('usb-{}-{}'.format(r['run'],r['ms']))
    before=r['event']
assert any(i for i in expected), 'simulation produced no USB change to notify'
assert {i for _,i,_ in notify.worker.sent}==expected, ('actual loop did not forward exactly the USB changes',notify.error,expected,notify.worker.sent)
assert all(p['event_type'] in ('usb_up','usb_down') and set(p)=={'event_type','utc','estimated'} for p,_,_ in notify.worker.sent)
assert len({i for _,i,_ in notify.worker.sent})==len(notify.worker.sent), 'normal events delivered twice'
assert notify.error is None, notify.error
print('PASS actual main loop sends up/down change notifications; all clock checks preserved')
