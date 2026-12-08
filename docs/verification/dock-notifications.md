# Dock change notification verification

08122026. Owner: Beltsazar Krisetya. Receipt belongs to the Pico clock project;
budget 8 KiB; retire with this feature after its replacement is verified.

## Request

The 08122026 10:46 GMT alert showed only a raw UTC stamp, went to the main DM
and covered connections only. The owner asked for a more helpful time and date,
delivery to the Pico Telegram topic and an alert when the dock is unplugged.

## Receiver (sm-pi), installed and read back

- Route `pico-dock`: events `usb_up`, `usb_down`; prompt `{text}`; script
  `pico-dock-format.py`; deliver-only to Telegram chat `176804334`, topic
  `201237`. The HMAC secret and signature scheme were not changed. Hot reload
  confirmed in the gateway log, no restart.
- `~/.hermes/scripts/pico-dock-format.py` is byte-identical to
  `receiver/pico-dock-format.py` (checked by `tests/receiver_format_sim.py`).
- Accepts the earlier firmware field `when`, so the message format improved
  before the board update.

## Board, installed and read back

Serial `04a212ce9def14d2`, over bk-air USB, without a reset. Before: `main.py`
`1fa60ce7afa1…`, previous `docknotify.py` `9ea76bb227fc…`, screen `clock`, focus
`ready` 1500000 ms, Wi-Fi and time sync true, outbox idle, cursor `(4,
312563934)`. After: `docknotify.py` `e949ef29a81d…`, swapped in place with the
same worker thread and cursor. The previous file stays on the board as
`docknotify.prev.py` for rollback. The main loop resumed; a passive 6 s serial
read showed no prompt or traceback.

## Tests

- Receiver: UK time with GMT and BST, UK date across midnight, estimated, late,
  unknown time, test label, earlier firmware payloads, script stdin/stdout
  contract and installed-copy identity.
- Board logic: up and down changes in order across a power cycle, repeats after
  restarts skipped, original time reconstruction, retry with a new request ID,
  `duplicate` not treated as delivered, unknown time sent as `null`, HMAC,
  nonblocking worker, TLS and acknowledgement flash-failure recovery.
- The real `main.py` loop under CPython sent exactly the simulated changes (up,
  down, up) and kept all 34 clock checks.
- Six deliberately broken variants were rejected: repeats sent, down after an
  unknown state, up only, reused request ID, `duplicate` counted as delivered
  and a lost estimated flag.

## End-to-end delivery

- 11:16 GMT: labelled `usb_down` test, signed like the Pico, through the public
  route: `delivered` to topic 201237.
- 11:20 GMT: labelled `usb_up` test sent by the Pico itself over its own Wi-Fi
  with the new code: `delivered`.
- 11:26 GMT: date changed from `Tuesday 08122026` (hard to read) to
  `today, Tue 08/12/2026`, with `yesterday` where true. Receiver-only change;
  labelled `usb_up` test `delivered`.
- Not yet observed: a real unplug and replug with the new code.
