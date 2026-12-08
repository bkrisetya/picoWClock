"""Receiver wording and UK time for the pico-dock route. No network."""
import importlib.util, json, pathlib, subprocess, sys
from datetime import datetime, timezone
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[1]
SOURCE=ROOT/'receiver/pico-dock-format.py'
spec=importlib.util.spec_from_file_location('pico_dock_format',SOURCE)
assert spec is not None and spec.loader is not None
f=importlib.util.module_from_spec(spec); spec.loader.exec_module(f)

def at(s): return datetime.strptime(s,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)

def test_wording_and_uk_time():
    now=at('2026-12-08T10:46:50Z')
    assert f.render({'event_type':'usb_up','utc':'2026-12-08T10:46:38Z','estimated':False},now)==\
        'Dock: laptop connected\n10:46 GMT today, Tue 08/12/2026'
    # BST applies in summer; the date follows the UK day, not the UTC day.
    assert f.render({'event_type':'usb_down','utc':'2026-07-01T23:30:00Z'},at('2026-07-01T23:30:30Z'))==\
        'Dock: laptop disconnected or asleep\n00:30 BST today, Thu 02/07/2026'

def test_estimated_late_and_unknown():
    text=f.render({'event_type':'usb_down','utc':'2026-12-08T09:00:00Z','estimated':True},at('2026-12-08T09:03:10Z'))
    assert text=='Dock: laptop disconnected or asleep\nabout 09:00 GMT today, Tue 08/12/2026\nSent 3 min late', text
    assert f.render({'event_type':'usb_up','utc':'2026-12-06T09:00:00Z'},at('2026-12-08T10:30:00Z'))==\
        'Dock: laptop connected\n09:00 GMT, Sun 06/12/2026\nSent 2 days late'
    # 'Yesterday' follows the UK day of the event, not the delay length.
    assert f.render({'event_type':'usb_down','utc':'2026-12-07T23:00:00Z'},at('2026-12-08T00:10:00Z'))==\
        'Dock: laptop disconnected or asleep\n23:00 GMT yesterday, Mon 07/12/2026\nSent 1 h 10 min late'
    assert f.render({'event_type':'usb_up','utc':None},at('2026-12-08T10:00:00Z'))==\
        'Dock: laptop connected\nTime unknown (the Pico clock had not synced yet)'
    assert f.render({'event_type':'other','utc':'2026-12-08T09:00:00Z'},at('2026-12-08T09:00:00Z')) is None
    assert f.render({'event_type':'usb_up','utc':'2026-12-08T09:00:00Z','test':True},at('2026-12-08T09:00:00Z')).startswith('Test only: ')

def test_firmware_before_08122026():
    now=at('2026-12-08T10:46:50Z')
    assert f.render({'event_type':'usb_up','when':'2026-12-08T10:46:38Z','note':''},now)==\
        'Dock: laptop connected\n10:46 GMT today, Tue 08/12/2026'
    assert f.render({'event_type':'usb_up','when':'2026-12-08T10:40:00Z (estimated)','note':'Delayed'},now).startswith(
        'Dock: laptop connected\nabout 10:40 GMT')
    assert f.render({'event_type':'usb_up','when':'Time not recorded (Pico clock was not synchronised)'},now).endswith('Time unknown (the Pico clock had not synced yet)')

def test_script_contract():
    run=lambda data: subprocess.run([sys.executable,'-I',str(SOURCE)],input=data,capture_output=True,text=True)
    r=run(json.dumps({'event_type':'usb_up','utc':'2026-12-08T10:46:38Z','estimated':False}))
    out=json.loads(r.stdout); assert r.returncode==0 and out['event_type']=='usb_up' and out['text'].startswith('Dock: laptop connected')
    r=run(json.dumps({'event_type':'usb_other'})); assert r.returncode==0 and r.stdout=='', 'unknown events must be dropped'
    r=run('not json'); assert r.returncode!=0 and r.stdout==''
    installed=pathlib.Path.home()/'.hermes/scripts/pico-dock-format.py'
    if installed.exists():
        assert installed.read_bytes()==SOURCE.read_bytes(), 'installed receiver script differs from the repository copy'


if __name__=='__main__':
    for t in (test_wording_and_uk_time,test_estimated_late_and_unknown,test_firmware_before_08122026,test_script_contract):
        t(); print('PASS',t.__name__)
    print('ALL PASS (receiver format)')
