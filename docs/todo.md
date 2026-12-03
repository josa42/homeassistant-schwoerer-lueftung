# Follow-ups

Deliberately left undone rather than dropped. None of these block a release;
they are recorded so they are not rediscovered from scratch.

- **Turn the readback re-writes on.** `WRITE_READBACK_RETRIES` ships at 0, so a
  write is read back and a mismatch reported without anything being re-sent.
  Verification assumes a register reads back what was written to it, and no
  hardware has confirmed that: a register the firmware self-clears or
  normalises, and the shock ventilation trigger at 111 is the obvious suspect,
  would turn every write to it into three and an error line. Watch the log for
  `but the device still reads`, then raise it to 2. Until then the
  Schreibdisziplin row "Readback-Verifikation mit Retry" is only half met. See
  [ADR 0006](adr/0006-serialized-write-queue.md).
- **Probe at setup to auto-detect sub-systems.** Reading one register per
  optional component would settle whether the device has heating and a ground
  heat exchanger, and retire the `device_type` and `has_ground_heat_exchanger`
  questions from the config flow. The component split makes this small: see
  [ADR 0003](adr/0003-components-by-hardware-subsystem.md). Telling a missing
  register from a failing one is already solved: only Illegal Data Address
  counts, as in [ADR 0008](adr/0008-skip-registers-the-firmware-refuses.md),
  which drops single fields the same way.
- **Split readings from settings onto separate coordinator intervals.**
  Everything is on one 30-second poll. Setpoints and schedules do not change on
  their own and could be read far less often.
- **Publish the device layer to PyPI.** Only needed if the integration is ever
  submitted to Home Assistant Core, which requires the device library to live
  outside the integration. `device/` imports nothing from Home Assistant, so the
  split is already possible.
- **Check the heat pump status bit field in summer.** The guess in
  [registers.md](registers.md#heat-pump-status) reads the codes as bits: 1
  compressor, 4 heating, 16 cooling, 32 refrigerant circuit reversed. Only the
  compressor bit is backed by data. Run the heat pump in cooling mode for a few
  minutes: if 49 has the circuit reversed, T7 runs hot and T8 cold, as during
  a defrost. Not done in winter, since it cools the house.
- **Drop the fallbacks for Home Assistant before 2026.11.** The device
  registration in `coordinator.py` and the temperatures in `climate.py` use
  the APIs of 2026.11 when Home Assistant has them, and the old ones
  otherwise: the minimum is still 2026.9.0, and
  pytest-homeassistant-custom-component has no release for 2026.11 or later
  yet. Once it has, move the tests to it, raise the minimum to 2026.11, and
  keep only the new branches. The old APIs stop working in 2027.11 (climate)
  and 2027.12 (device info).
- **Decide whether the room devices become child devices.** Home Assistant
  2026.11 added child devices (`ChildDeviceInfo` with `parent_device_id`) as an
  alternative to linking with `via_device_id`. Child devices are meant for
  parts of one product, `via_device` for separate products behind a gateway,
  and the room sensors are somewhere in between. As children they could drop
  the "WGT - " prefix from their names.
