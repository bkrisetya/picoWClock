#!/usr/bin/env python3
"""Webhook route script for the sm-pi 'pico-dock' route.

The Pico sends facts only: event_type (usb_up or usb_down), utc (ISO time, or
null when its clock had not synced) and estimated (time reconstructed after a
restart). Wording and UK local time live here, so they can change without a
USB redeploy. Firmware before 08122026 sent 'when' instead of 'utc'; it is
still accepted.

Installed copy: ~/.hermes/scripts/pico-dock-format.py (keep identical).
Reads the payload on stdin, prints it back with a 'text' field. Prints nothing
for an unknown event, which makes the receiver ignore it.
"""
import json
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo('Europe/London')
HEAD = {'usb_up': 'Dock: laptop connected',
        'usb_down': 'Dock: laptop disconnected or asleep'}


def event_time(payload):
    utc = payload.get('utc')
    estimated = payload.get('estimated') is True
    when = payload.get('when')
    if utc is None and isinstance(when, str) and when.startswith('20'):
        utc, estimated = when.split(' ')[0], when.endswith('(estimated)')
    if not isinstance(utc, str):
        return None, estimated
    try:
        return datetime.strptime(utc, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc), estimated
    except ValueError:
        return None, estimated


def duration(seconds):
    minutes = int(seconds // 60)
    if minutes < 60:
        return '{} min'.format(minutes)
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return '{} h {} min'.format(hours, minutes)
    return '{} days'.format(hours // 24)


def render(payload, now):
    head = HEAD.get(payload.get('event_type'))
    if head is None:
        return None
    if payload.get('test') is True:
        head = 'Test only: ' + head
    at, estimated = event_time(payload)
    if at is None:
        return head + '\nTime unknown (the Pico clock had not synced yet)'
    local = at.astimezone(UK)
    days = (now.astimezone(UK).date() - local.date()).days
    day = {0: ' today', 1: ' yesterday'}.get(days, '')
    line = (('about ' if estimated else '') + local.strftime('%H:%M %Z') + day
            + local.strftime(', %a %d/%m/%Y'))
    late = (now - at).total_seconds()
    if late >= 120:
        line += '\nSent {} late'.format(duration(late))
    return head + '\n' + line


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 1
    if not isinstance(payload, dict):
        return 1
    text = render(payload, datetime.now(timezone.utc))
    if text is None:
        return 0
    payload['text'] = text
    print(json.dumps(payload))
    return 0


if __name__ == '__main__':
    sys.exit(main())
