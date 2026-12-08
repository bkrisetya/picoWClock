"""Change-only outbox (USB up and down) over the existing bounded history. No live network."""
import importlib.util, json, pathlib, sys, tempfile
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[1]
SOURCE=ROOT/'docknotify.py'
assert SOURCE.exists(), 'connect-only notification delivery is not implemented'
spec=importlib.util.spec_from_file_location('docknotify',SOURCE)
assert spec is not None and spec.loader is not None
n=importlib.util.module_from_spec(spec); spec.loader.exec_module(n)

class Worker:
    def __init__(self): self.sent=[]; self.result: bool | None=None
    def submit(self, payload, delivery, timestamp):
        self.sent.append((payload,delivery,timestamp))
    def poll(self):
        out=self.result; self.result=None; return out

def append(d,event,ms,utc: str | None='2026-12-04T17:00:00Z',run=1):
    with open(pathlib.Path(d)/'dock-history.jsonl','a') as f:
        f.write('\n'+json.dumps(dict(v=1,event=event,ms=ms,utc=utc,run=run))+'\n')

def sent_ids(w): return [i for _,i,_ in w.sent]

def deliver(notify,w,now):
    """Tick until the outbox is idle, acknowledging every submission."""
    for step in range(40):
        before=len(w.sent); notify.tick(now+step*3000,True)
        if len(w.sent)>before: w.result=True

def test_changes_persistent_delivery():
    with tempfile.TemporaryDirectory() as d:
        append(d,'up',10)  # Installation must not replay last week's events.
        w=Worker(); notify=n.DockNotify({},directory=d,worker=w)
        notify.tick(1000,True); assert not w.sent, 'installation replayed old activity'
        append(d,'down',2000); append(d,'up',4000)
        notify.tick(4000,False); assert not w.sent, 'offline delivery attempted'
        # A new notifier (power cycle) must discover unacknowledged events, oldest first.
        notify=n.DockNotify({},directory=d,worker=w)
        notify.tick(5000,True)
        assert sent_ids(w)==['usb-1-2000'], w.sent
        assert w.sent[0][0]=={'event_type':'usb_down','utc':'2026-12-04T17:00:00Z','estimated':False}, w.sent[0][0]
        w.result=True; notify.tick(6000,True); notify.tick(7000,True)
        assert sent_ids(w)==['usb-1-2000','usb-1-4000'] and w.sent[1][0]['event_type']=='usb_up'
        w.result=True; notify.tick(8000,True)
        again=n.DockNotify({},directory=d,worker=Worker()); again.tick(9000,True)
        assert not again.worker.sent, 'acknowledged event replayed after a power cycle'
        assert (pathlib.Path(d)/'dock-notify-cursor.json').stat().st_size <= 128

def test_repeats_are_not_changes():
    with tempfile.TemporaryDirectory() as d:
        w=Worker(); notify=n.DockNotify({},directory=d,worker=w)
        # Fresh history: a down with no known earlier state is not news.
        append(d,'start',0); append(d,'down',1000)
        # Pico restarted while still undocked: another down, still not news.
        append(d,'start',0,run=2); append(d,'down',1000,run=2)
        append(d,'up',5000,run=2)
        # Pico restarted while docked: a second up is not a new connection.
        append(d,'start',0,run=3); append(d,'up',1000,run=3)
        # Laptop unplugged; the Pico restarted and logged down before its clock synced.
        append(d,'start',0,run=4,utc=None); append(d,'down',1200,run=4,utc=None)
        append(d,'time_anchor',31200,run=4,utc='2026-12-04T17:10:30Z')
        deliver(notify,w,10000)
        assert sent_ids(w)==['usb-2-5000','usb-4-1200'], w.sent
        assert w.sent[1][0]=={'event_type':'usb_down','utc':'2026-12-04T17:10:00Z','estimated':True}, w.sent[1][0]
        assert notify.cursor==(4,1200), notify.cursor
        again=n.DockNotify({},directory=d,worker=Worker()); deliver(again,again.worker,500000)
        assert not again.worker.sent, 'skipped repeats or sent changes replayed'

def test_original_time_and_retry():
    with tempfile.TemporaryDirectory() as d:
        w=Worker(); notify=n.DockNotify({},directory=d,worker=w)
        append(d,'up',1000,utc=None)
        append(d,'time_anchor',121000,utc='2026-12-04T17:02:00Z')
        notify.tick(200000,True)
        assert w.sent[0][0]=={'event_type':'usb_up','utc':'2026-12-04T17:00:00Z','estimated':True}, 'missing original-time reconstruction'
        first=w.sent[0][1]
        w.result=False; notify.tick(201000,True)
        notify.tick(202000,True); assert len(w.sent)==1, 'failure busy-loop'
        notify.tick(231000,True)
        assert w.sent[-1][1]==first and len(w.sent)==2, 'failed event lost or delivery identity changed'
        w.result=True; notify.tick(232000,True)
        assert notify.cursor==(1,1000)

def test_unknown_time_is_sent_as_null():
    with tempfile.TemporaryDirectory() as d:
        w=Worker(); notify=n.DockNotify({},directory=d,worker=w)
        append(d,'up',1000,utc=None)
        notify.tick(2000,True)
        assert w.sent[0][0]=={'event_type':'usb_up','utc':None,'estimated':False}, w.sent

def test_hmac_and_nonblocking_worker():
    import hmac, hashlib, threading
    assert hasattr(n,'HttpsWorker'), 'HTTPS background delivery is missing'
    assert n._hmac(b'fixture-key',b'100.payload') == hmac.new(b'fixture-key',b'100.payload',hashlib.sha256).hexdigest()
    entered=threading.Event(); release=threading.Event(); finished=threading.Event()
    def post(config,payload,delivery,timestamp):
        entered.set()
        assert release.wait(5), 'worker test release missing'
        finished.set()
        return True
    w=n.HttpsWorker({},post=post)
    try:
        w.submit({'event_type':'usb_up'},'usb-1-1','1')
        assert entered.wait(5), 'network worker did not start'
        assert w.poll() is None, 'delivery completion invented while network is blocked'
        # Calling code is still running while the network worker is blocked.
        release.set(); assert finished.wait(5)
        result=None
        for _ in range(200):
            result=w.poll()
            if result is not None: break
            __import__('time').sleep(0.005)
        assert result is True
    finally:
        release.set(); w.stop()

def test_ack_flash_failure_is_retryable():
    with tempfile.TemporaryDirectory() as d:
        w=Worker(); notify=n.DockNotify({},directory=d,worker=w)
        append(d,'up',1000)
        notify.tick(2000,True)
        save=notify._save
        def fail(cursor): raise OSError('flash temporarily unavailable')
        notify._save=fail
        w.result=True; notify.tick(3000,True)
        assert notify.cursor==(0,0), 'failed cursor write was treated as committed'
        notify._save=save
        notify.tick(40000,True)
        assert notify.cursor==(1,1000), 'successful delivery stuck after a cursor-write failure'
        assert len(w.sent)==1, 'cursor-write retry repeated the network send'

def test_nonblocking_tls_and_deadline():
    from unittest.mock import patch
    import types
    response=b'HTTP/1.1 200 OK\r\nContent-Length: 23\r\n\r\n{"status": "delivered"}'
    # Use the real body length, including the JSON spacing.
    body=b'{"status": "delivered"}'
    response=b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body
    class Raw:
        def settimeout(self,t): pass
        def connect(self,a): pass
        def setblocking(self,b): assert b is False
        def close(self): pass
    class TLS:
        def __init__(self,forever=False): self.data=response; self.calls=0; self.forever=forever; self.written=b''
        def write(self,data):
            self.calls+=1
            if self.forever or self.calls==1: return None
            self.written+=data
            return len(data)
        def read(self,size):
            self.calls+=1
            if self.calls%2: return None
            part=self.data[:size]; self.data=self.data[size:]; return part
        def close(self): pass
    clock=[0]
    def sleep(seconds): clock[0]+=int(seconds*1000)
    stream=TLS()
    class Context:
        def __init__(self,p): pass
        def load_verify_locations(self,**kw): pass
        def wrap_socket(self,raw,**kw):
            assert kw.get('do_handshake_on_connect') is False, 'TLS handshake can block the Pico'
            assert kw.get('server_hostname')=='fixture.invalid'
            return stream
    fake_socket=types.SimpleNamespace(AF_INET=2,SOCK_STREAM=1,getaddrinfo=lambda *a:[(2,1,0,'',('1.2.3.4',443))],socket=lambda *a:Raw())
    fake_ssl=types.SimpleNamespace(SSLContext=Context,PROTOCOL_TLS_CLIENT=1,CERT_REQUIRED=2)
    fake_time=types.SimpleNamespace(ticks_ms=lambda:clock[0],ticks_diff=lambda a,b:a-b,sleep=sleep)
    config={'host':'fixture.invalid','path':'/webhooks/test','secret':'fixture'}
    with patch.dict(sys.modules,{'socket':fake_socket,'ssl':fake_ssl}),patch.object(n,'time',fake_time):
        assert n._post(config,{},'fixture-delivery','1') is True
        assert b'X-Request-ID: fixture-delivery-1\r\n' in stream.written, 'retry attempt lacks a distinct request ID'
        stream=TLS()
        stream.data=stream.data.replace(b'delivered',b'duplicate')
        assert n._post(config,{},'fixture-delivery','2') is False, 'receiver dedupe alone is not proof of Telegram delivery'
        assert b'X-Request-ID: fixture-delivery-2\r\n' in stream.written
        stream=TLS(forever=True); clock[0]=0
        try: n._post(config,{},'fixture-delivery','1')
        except OSError: pass
        else: raise AssertionError('stalled TLS did not hit its transaction deadline')
        assert 15000 <= clock[0] <= 25000, clock


if __name__=='__main__':
    test_changes_persistent_delivery()
    print('PASS up and down changes, persistent delivery')
    test_repeats_are_not_changes()
    print('PASS repeats after restarts are not sent')
    test_original_time_and_retry()
    print('PASS original time and retry')
    test_unknown_time_is_sent_as_null()
    print('PASS unknown time is sent as null')
    test_hmac_and_nonblocking_worker()
    print('PASS HMAC and nonblocking worker')
    test_ack_flash_failure_is_retryable()
    print('PASS acknowledgement flash-failure recovery')
    test_nonblocking_tls_and_deadline()
    print('PASS nonblocking verified TLS and transaction deadline')
