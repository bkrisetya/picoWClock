"""Dock change notifications (USB up and down). The bounded USB history is the
durable outbox. Only changes are sent: a repeat of the last state (for example
after the Pico restarts) is skipped. The sm-pi receiver formats the message."""
import json
import os
import time


def _parse_utc(stamp):
    fields = (int(stamp[0:4]), int(stamp[5:7]), int(stamp[8:10]),
              int(stamp[11:13]), int(stamp[14:16]), int(stamp[17:19]), 0, 0, 0)
    # MicroPython treats this as UTC. CPython test runs set TZ=UTC explicitly.
    return int(time.mktime(fields))


def _format_utc(epoch):
    return '{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}Z'.format(*time.gmtime(epoch)[:6])


class DockNotify:
    def __init__(self, config, directory='.', worker=None):
        self.directory = directory
        self.path = directory + '/dock-notify-cursor.json'
        self.worker = worker
        self.pending = None
        self.pending_result = None
        self.next_try = 0
        self.error = None
        self.delivered = 0
        self.scanned = None
        try:
            if os.stat(self.path)[6] > 128:
                raise ValueError('Notification cursor exceeds byte budget')
            with open(self.path) as f:
                self.cursor = tuple(json.load(f))
            if len(self.cursor) != 2 or not all(isinstance(v, int) and v >= 0 for v in self.cursor):
                raise ValueError('Invalid notification cursor')
        except OSError as e:
            if e.args and e.args[0] != 2:
                raise
            # First installation starts now, not with historical attendance alerts.
            self.cursor = (0, 0)
            for row in self._rows():
                self.cursor = max(self.cursor, self._key(row))
            self._save(self.cursor)
        if self.worker is None:
            self.worker = HttpsWorker(config)

    def _rows(self):
        for name in ('dock-history.previous.jsonl', 'dock-history.jsonl'):
            path = self.directory + '/' + name
            try:
                if os.stat(path)[6] > 16384:
                    raise ValueError('USB history exceeds notification scan budget')
                with open(path) as f:
                    for line in f:
                        try:
                            row = json.loads(line)
                            if (isinstance(row, dict) and row.get('v') == 1
                                    and isinstance(row.get('run'), int) and row['run'] >= 1
                                    and isinstance(row.get('ms'), int) and row['ms'] >= 0):
                                yield row
                        except ValueError:
                            pass
            except OSError as e:
                if e.args and e.args[0] != 2:
                    raise

    def _key(self, row):
        return (row['run'], row['ms'])

    def _save(self, cursor):
        with open(self.path + '.tmp', 'w') as f:
            json.dump(cursor, f)
        os.rename(self.path + '.tmp', self.path)

    def _next_change(self):
        """Earliest unsent up/down record, and the up/down state recorded before it."""
        row = None
        for candidate in self._rows():
            key = self._key(candidate)
            if candidate.get('event') in ('up', 'down') and key > self.cursor:
                if row is None or key < self._key(row):
                    row = candidate
        if row is None:
            return None, None
        before = None
        for candidate in self._rows():
            key = self._key(candidate)
            if candidate.get('event') in ('up', 'down') and key < self._key(row):
                if before is None or key > self._key(before):
                    before = candidate
        return row, (before['event'] if before else None)

    def _payload(self, row, rows):
        utc = row.get('utc')
        estimated = False
        if not utc:
            anchor = None
            for r in rows:
                if r['run'] == row['run'] and r.get('utc'):
                    if anchor is None or abs(r['ms'] - row['ms']) < abs(anchor['ms'] - row['ms']):
                        anchor = r
            if anchor:
                epoch = _parse_utc(anchor['utc']) + (row['ms'] - anchor['ms']) // 1000
                utc = _format_utc(epoch)
                estimated = True
        return {'event_type': 'usb_' + row['event'], 'utc': utc or None, 'estimated': estimated}

    def tick(self, now, online):
        if now < self.next_try:
            return
        try:
            if self.pending is not None:
                result = self.pending_result
                if result is None:
                    result = self.worker.poll()
                    self.pending_result = result
                if result is None:
                    return
                if result:
                    self._save(self.pending)
                    self.cursor = self.pending
                    self.delivered += 1
                    self.scanned = None
                    self.error = None
                else:
                    self.error = 'Delivery failed; retained for retry'
                self.pending = None
                self.pending_result = None
                self.next_try = now + (1000 if result else 30000)
                return
            if not online:
                return
            sizes = []
            for name in ('dock-history.previous.jsonl', 'dock-history.jsonl'):
                try:
                    sizes.append(os.stat(self.directory + '/' + name)[6])
                except OSError:
                    sizes.append(0)
            if self.scanned == sizes:
                self.next_try = now + 2000
                return
            row, before = self._next_change()
            if row is None:
                self.scanned = sizes
                self.next_try = now + 2000
                return
            key = self._key(row)
            if not ((row['event'] == 'up' and before != 'up')
                    or (row['event'] == 'down' and before == 'up')):
                # No change for the owner, e.g. the Pico restarted in the same state.
                self._save(key)
                self.cursor = key
                return
            payload = self._payload(row, self._rows())
            self.worker.submit(payload, 'usb-{}-{}'.format(*key), str(int(time.time())))
            self.pending = key
        except Exception as e:
            self.error = type(e).__name__
            self.next_try = now + 30000


def _hmac(key, data):
    import hashlib
    import binascii
    if len(key) > 64:
        key = hashlib.sha256(key).digest()
    key += b'\x00' * (64 - len(key))
    inner = bytes(x ^ 0x36 for x in key)
    outer = bytes(x ^ 0x5c for x in key)
    return binascii.hexlify(hashlib.sha256(outer + hashlib.sha256(inner + data).digest()).digest()).decode()


def _read_exact(stream, count):
    data = b''
    while len(data) < count:
        part = stream.read(count - len(data))
        if not part:
            raise OSError('Short HTTPS response')
        data += part
    return data


def _line(stream, limit=1024):
    data = b''
    while not data.endswith(b'\r\n'):
        if len(data) >= limit:
            raise ValueError('HTTPS line too long')
        data += _read_exact(stream, 1)
    return data


class _TlsIO:
    """Retry nonblocking TLS within one deadline, yielding between attempts."""
    def __init__(self, stream):
        self.stream = stream
        self.start = self._now()

    def _now(self):
        return getattr(time, 'ticks_ms')() if hasattr(time, 'ticks_ms') else int(time.monotonic() * 1000)

    def _call(self, method, arg):
        while True:
            now = self._now()
            elapsed = getattr(time, 'ticks_diff')(now, self.start) if hasattr(time, 'ticks_diff') else now - self.start
            if elapsed >= 20000:
                raise OSError('HTTPS transaction timed out')
            try:
                result = method(arg)
                if result is not None:
                    return result
            except OSError as e:
                if (not e.args or e.args[0] != 11) and type(e).__name__ not in ('SSLWantReadError', 'SSLWantWriteError'):
                    raise
            time.sleep(0.02)

    def read(self, count):
        return self._call(self.stream.read, count)

    def write(self, data):
        return self._call(self.stream.write, data)

    def close(self):
        self.stream.close()


def _post(config, payload, delivery, timestamp):
    import socket
    import ssl
    host, path = config['host'], config['path']
    body = json.dumps(payload).encode()
    signature = _hmac(config['secret'].encode(), timestamp.encode() + b'.' + body)
    request = ('POST {} HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\n'
               'Content-Length: {}\r\nConnection: close\r\nX-Webhook-Timestamp: {}\r\n'
               'X-Webhook-Signature-V2: {}\r\nX-Request-ID: {}\r\n\r\n').format(
                   path, host, len(body), timestamp, signature,
                   # One request ID per attempt: the receiver keeps an ID even when its
                   # Telegram send failed, so a reused ID would be answered 'duplicate'.
                   delivery + '-' + timestamp).encode() + body
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=config.get('ca_file', 'notify-ca.pem'))
    addresses = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)
    # RP2 has IPv4 Wi-Fi. Avoid unusable IPv6 answers from dual-stack DNS.
    address = next(a for a in addresses if a[0] == socket.AF_INET)
    raw = socket.socket(address[0], address[1], address[2])
    stream = None
    try:
        raw.settimeout(5)
        raw.connect(address[-1])
        raw.setblocking(False)
        stream = _TlsIO(ctx.wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False))
        offset = 0
        while offset < len(request):
            count = stream.write(request[offset:])
            if not count:
                raise OSError('Short HTTPS write')
            offset += count
        status = _line(stream).split()[1]
        headers = {}
        for _ in range(40):
            line = _line(stream)
            if line == b'\r\n':
                break
            key, value = line.split(b':', 1)
            headers[key.lower()] = value.strip().lower()
        else:
            raise ValueError('Too many HTTPS headers')
        if status != b'200':
            return False
        data = b''
        if headers.get(b'transfer-encoding') == b'chunked':
            while True:
                size = int(_line(stream).split(b';')[0].strip(), 16)
                if not size:
                    break
                if size < 0 or len(data) + size > 1024:
                    raise ValueError('HTTPS body too large')
                data += _read_exact(stream, size)
                if _read_exact(stream, 2) != b'\r\n':
                    raise ValueError('Invalid HTTPS chunk')
        else:
            size = int(headers.get(b'content-length', b'-1'))
            if not 0 <= size <= 1024:
                raise ValueError('HTTPS body length missing or too large')
            data = _read_exact(stream, size)
        return json.loads(data).get('status') == 'delivered'
    finally:
        if stream is not None:
            stream.close()
        raw.close()


class HttpsWorker:
    """One Pico core-1 worker; never perform DNS/TLS in the display loop."""
    def __init__(self, config, post=None):
        import _thread
        self.config = config
        self.post = post or _post
        self.lock = _thread.allocate_lock()
        self.job = None
        self.result = None
        self.running = True
        self.error = None
        import sys
        if sys.platform == 'rp2':
            _thread.stack_size(32768)
        _thread.start_new_thread(self._run, ())

    def submit(self, payload, delivery, timestamp):
        with self.lock:
            if self.job is not None:
                raise OSError('Notification worker is busy')
            self.result = None
            self.job = (payload, delivery, timestamp)

    def poll(self):
        with self.lock:
            result = self.result
            self.result = None
            return result

    def stop(self):
        self.running = False

    def _run(self):
        while self.running:
            with self.lock:
                job = self.job
            if job is None:
                time.sleep(0.05)
                continue
            try:
                result = bool(self.post(self.config, *job))
                self.error = None
            except Exception as e:
                result = False
                self.error = type(e).__name__
            with self.lock:
                self.job = None
                self.result = result
