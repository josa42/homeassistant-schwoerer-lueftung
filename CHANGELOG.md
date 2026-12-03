# Changelog

Releases before 2.0.0 are described on the
[releases page](https://github.com/josa42/homeassistant-schwoerer-lueftung/releases).

## 2.4.0 - 2026-12-03

### Added

- **The documentation is also in German.** `README.de.md` and
  `docs/manual_installation.de.md` sit next to the English versions, with a
  language switch at the top of each, and name entities as the German
  interface does.
- **A mock WGT to develop against without the hardware.** `make dev-up`
  starts it next to the dev instance of Home Assistant, which reaches it as
  `host.docker.internal`. It serves the documented register map, refuses
  reads the way the controller does, and simulates fans, shock ventilation,
  heating and the clock.

### Changed

- **Reconfiguring changes every setting, not only the IP address.** The device
  type, the ground heat exchanger and the number of rooms can be corrected
  without removing the integration, so a room missed during setup is added in
  place (#7). Rooms beyond a lower number, and the entities of hardware no
  longer selected, are removed.
- **The integration declares its category, fans and ventilation under
  climate.** The Marketplace in Home Assistant 2026.11 browses integrations by
  category.

### Fixed

- **Home Assistant 2026.12 no longer warns about how the device is
  registered.** From 2026.11 on it is registered through the new device API
  instead of the dict form that stops working in Home Assistant 2027.12.
- **Home Assistant 2026.12 no longer warns about the room thermostats.** From
  2026.11 on they report their temperatures through the native climate API,
  as Home Assistant 2027.11 will require.
- **The German name of the outdoor temperature is spelled correctly.** It read
  „Außentemperartur (T10)“. Existing entity IDs keep the old spelling, since
  renaming a translation does not change them.
- **A change made through a service call names its cause in the logbook.**
  Home Assistant credits a state change to the call before it for five
  seconds, and the device reports a write only once it has read it back and
  been polled, which often takes longer. The change then showed with no cause,
  as if the unit had made it. An entity now holds the call's context until the
  device reports the value written.

## 2.3.2 - 2026-11-05

### Fixed

- **The heat pump status no longer shows as unknown while it defrosts.** The
  unit reports two codes the datasheet does not list while it reverses the
  refrigerant circuit to defrost the evaporator. They now show as
  "Defrost starting" while the compressor is stopped and "Defrosting" once
  it runs.

## 2.3.1 - 2026-11-01

### Added

- **The documents the integration is based on are in the repository.** The
  Modbus parameter list, the DIBt approval and the manufacturer's device
  descriptions are in `docs/references`, each with a note on its source, date
  and contents, including where the temperature sensors sit in the air path.

### Fixed

- **The heat pump status no longer shows as unknown at the end of a heating
  run.** The unit reports a code the datasheet does not list for about half
  a minute after the compressor stops. It now shows as "Stopping".

## 2.3.0 - 2026-10-31

### Added

- **The IP address can be changed without re-adding the unit.** Reconfigure
  the integration and enter the new address. Entities, history, and the
  devices with their names and areas stay as they are.

### Fixed

- **A scheduled poll no longer runs in the middle of a write burst.** The
  write queue paced only its own requests, so the 30-second poll could slot
  its block reads in between queued writes, which is what loses writes on this
  device. Polls, write bursts and the diagnostics read now take turns.

- **Unknown status codes are logged.** A code missing from the datasheet's
  tables shows as unknown, as before, and is now logged once with its value so
  it can be reported and added.

- **Failed writes report a translated error.** They raised the coordinator's
  poll error type before.

### Changed

- **A WRT reads only the room temperatures.** The setpoint and heating
  registers of each room were read on every poll without any entity using
  them.

## 2.2.2 - 2026-10-17

### Fixed

- **Units missing some registers can be set up.** Firmware versions differ in
  which registers they serve, and the unit refuses a whole block for one
  address it lacks. A VentCube without 142-145 failed setup outright, and at
  runtime would have taken every ventilation entity down. Refused registers
  are now found on the first read, skipped, and their entities stay
  unavailable while the rest keep working. The diagnostics download lists them
  under `unserved`.

- **Setup checks only the fan control registers.** The connection test read
  the whole ventilation block, so one optional register could fail setup.

- **Setup tells a refused read from a failed connection.** The connection
  error now mentions that the unit accepts only one Modbus connection at a
  time, and a unit that answers but refuses the read gets its own message.

### Changed

- **The README covers the common setup failures.** A second Modbus
  connection blocking setup, and registers missing on older firmware.

- **Releases are built by the release workflow.** It runs CI, bumps the
  version, dates this changelog and publishes the release. Start it from the
  Actions tab or with `gh workflow run release -f version=<version>`.
  `scripts/release.sh` is gone.

- **CI calls the shared workflows in josa42/actions.** They moved there from
  josa42/gha-workflows.

- **`make release` starts the release workflow.** It releases a minor version
  when a `feat` commit landed since the last release and a patch otherwise.
  Pass `VERSION=major`, `VERSION=minor`, `VERSION=patch` or `VERSION=1.2.3`
  to choose yourself. Without a release yet, it asks for the first version.
  It refuses to start while local changes are not pushed, since the workflow
  releases what is on GitHub.

## 2.2.1 - 2026-10-01

### Fixed

- **Values set in quick succession no longer go missing.** Writing one field
  triggered a full device poll, so setting fifteen of them, which is what a
  controller does with six room setpoints, six modes, the fan level and two
  switches, fired fifteen polls of 34 register reads each over the one Modbus
  session the device grants. Those reads competed with the writes that were
  still going out, and some of the writes were silently discarded. Writes now
  go through a queue: one at a time, with a pause between them, keeping only
  the newest value per field, and one poll once the queue has drained instead
  of one per write. Each write is also read back, so a value the device accepts
  and then ignores is reported in the log rather than disappearing quietly.

### Changed

- Setting several values at once now writes them in sequence rather than all at
  once, so the last of a large batch reaches the device a few seconds after the
  first. Setting a single value returns as soon as the device has acknowledged
  it, which is sooner than before, because it no longer waits for a poll.

## 2.1.0 - 2026-09-14

### Added

- **Every room has its own temperature sensor.** A WGT previously exposed the
  room temperature only through the climate entity's `current_temperature`
  attribute, which cannot be graphed, put on a dashboard card, or fed to a
  threshold helper without a template wrapping it. WRT models already had the
  sensor and are unchanged. It costs no extra Modbus traffic: the register was
  already being read for the climate entity.

## 2.0.0 - 2026-09-07

A rewrite onto the Modbus architecture Home Assistant introduced in 2026.9.
Entities keep their IDs, so history, automations and dashboards survive the
upgrade and no reconfiguration is needed.

### Breaking

- **Home Assistant 2026.9.0 or newer is required.** The integration depends on
  the `modbus` integration and asks it for a unit.
- **The connection is shared.** The integration no longer opens its own socket,
  so another integration talking to the same unit no longer competes with it.
  The device serves one Modbus session at a time, which is what made that
  competition hurt.
- **The `raw_value` state attribute is gone from sensors.** It held the
  undecoded register word, which the diagnostics download now carries for every
  register at once. Anything reading `state_attr(..., 'raw_value')` needs the
  sensor's own state instead. `entity_type` and `room_number` are unchanged.
- **The "enable all sensors by default" setup question is gone.** Home Assistant
  applied it only when an entity was first registered, so the answer given
  during setup could never be changed afterwards. Enabling entities in bulk on
  the entity page does the same job and is reversible. Existing installs are
  unaffected: enabled and disabled state lives in the entity registry.

### Added

- A diagnostics download carrying the raw register map, per sub-system, with
  whichever sub-systems answered and whichever refused. It replays into the
  mock backend, so a bug report can become a regression test without hardware.
- The T9 temperature at register 208 and the device clock at 620 to 625, both
  found by probing and both off by default.
- Room entities go unavailable per sub-system. A unit that refuses the heating
  or ground heat exchanger registers now loses those entities alone instead of
  failing the whole poll.

### Changed

- **Most entities now ship enabled.** 66 of 69 are on by default for fresh
  installs. Since the rewrite reads every declared register whether or not an
  entity exists, enabling one costs no Modbus traffic. T9, the device clock and
  the per-room auxiliary heating binary sensor stay off. Existing installs keep
  whatever the entity registry holds.
- **Fewer round trips per poll.** Reads are planned as blocks over contiguous
  runs of registers rather than one request per address, so a fully subscribed
  poll costs around 32 reads where 1.x needed 40 or more. The interval is
  unchanged at 30 seconds.
- **Writes are range-checked before they reach the device.** Room setpoints and
  linear fan power are validated locally, where 1.x let the device reject them.
  The climate entity still clamps rather than raises, so a thermostat card
  asking for an out-of-range value behaves as before.
- **Scaled writes round where 1.x truncated.** On exact 0.1 boundaries the two
  agree; off boundary they differ by a tenth, so 21.99 now writes 220 where 1.x
  wrote 219. That is also more robust to float representation, where 21.9 can
  arrive as `21.900000000000002`.

### Fixed

- Per-room temperature sensors on a WRT came out unnamed. Their translation key
  was never in `strings.json`.
- Long-term statistics work again for the fan level sensors and the three
  countdowns (shock ventilation, device filter, upstream filter). They lost
  their state class back in January 2026, so Home Assistant had stopped
  recording them and raised a repair asking whether to delete the old
  statistics. The error message sensor deliberately keeps no state class: it
  reports a code, and the mean of an error code means nothing.
- `Temperatur T9`, the device clock and the per-room temperature sensor had no
  icon of their own and fell back to the device class default. A test now
  fails if an entity ships without one.
- The ground heat exchanger operating hours sensor is back after the rewrite
  dropped it.
- Room devices link to the ventilation unit by device ID. The identifier tuple
  is deprecated in 2026.9 and made Home Assistant log a warning naming this
  integration.
