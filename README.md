# Schwörer Lüftung Integration for Home Assistant

**English** | [Deutsch](README.de.md)

<!-- ha-marketplace:exclude-start -->
[![GitHub Release](https://img.shields.io/github/v/release/josa42/homeassistant-schwoerer-lueftung?style=flat-square)](https://github.com/josa42/homeassistant-schwoerer-lueftung/releases)
[![License](https://img.shields.io/github/license/josa42/homeassistant-schwoerer-lueftung?style=flat-square)](LICENSE)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg?style=flat-square)](https://hacs.xyz/)
<!-- ha-marketplace:exclude-end -->

A Home Assistant integration for [Schwörer](https://www.bauinfocenter.de/lueftung) ventilation and heating systems through Modbus TCP.

> [!TIP]
> Dashboard cards for this integration live in
> [homeassistant-schwoerer-lueftung-cards](https://github.com/josa42/homeassistant-schwoerer-lueftung-cards):
> a schematic of the unit's air path with every temperature sensor in place,
> and a per-room view of measured against target.

<br><br>

## Supported Devices

This integration supports Schwörer ventilation systems that communicate via Modbus TCP:

- **WGT (Wärmerückgewinnung mit Heizung)** - Ventilation with heat recovery and heating
- **WRT (Wärmerückgewinnung)** - Ventilation with heat recovery only

Both device types provide comprehensive monitoring and control of your ventilation system. WGT models include additional heating/cooling capabilities with multi-room climate control.

<br><br>

## Features

Control and monitor your Schwörer ventilation system with comprehensive Home Assistant integration supporting multiple operation modes, fan speed control, and 28+ sensors for system monitoring. WGT models add multi-room climate control with heat pump heating/cooling and per-room temperature management for up to 17 rooms.

<br><br>

## Requirements

- Home Assistant **2026.9.0** or newer
- Schwörer ventilation system with Modbus TCP connectivity
- Network connection to your ventilation unit

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=josa42&repository=homeassistant-schwoerer-lueftung&category=integration)

[Manual installation](docs/manual_installation.md) covers adding the repository
by hand and installing without HACS.
<!-- ha-marketplace:exclude-end -->

<br><br>

## Configuration

### Adding the Integration

1. Go to **Settings** → **Devices & Services**
2. Click **+ Add Integration**
3. Search for "Schwörer Lüftung"
4. Follow the configuration steps:

![Config](./docs/assets/config-v1.png)

#### Configuration Options

| Option                        | Description                                                   | Default  |
|-------------------------------|---------------------------------------------------------------|----------|
| **Host**                      | IP address of your Schwörer system                            | Required |
| **Device Type**               | WGT (with heating) or WRT (ventilation only)                  | WGT      |
| **Number of Rooms**           | Rooms with climate control (1-17)                             | 1        |
| **Has ground heat exchanger** | Enable if your system has a ground heat exchanger (EWT)       | Off      |

Every setting can be changed later, see
[Changing the settings](#changing-the-settings).

> [!TIP]
> Almost every entity is enabled on a fresh install. Three ship disabled: the undocumented T9 temperature, the device clock, and the per-room auxiliary heating binary sensor, which duplicates the switch next to it. Turn any of them on from the entity's own page.

<br><br>

## Entities

The integration creates various entity types depending on your device model:

### Central Entities

System-wide controls and monitoring:

![Config](./docs/assets/controls-v2.png)

<br><br>

| Type            | Entity                          | Description                                                    | States                                                      |
|-----------------|---------------------------------|----------------------------------------------------------------|-------------------------------------------------------------|
| **Sensor**      | Fan Level                       | Current fan speed                                              | `0`-`4` (`0` = off)                                         |
|                 | Supply Air Flow                 | Supply air flow percentage                                     | `0`-`100` %                                                 |
|                 | Exhaust Air Flow                | Exhaust air flow percentage                                    | `0`-`100` %                                                 |
|                 | Supply Fan Speed                | Supply fan rotation speed                                      | rpm                                                         |
|                 | Exhaust Fan Speed               | Exhaust fan rotation speed                                     | rpm                                                         |
|                 | Temperature T1-T10              | Multiple temperature sensors (outdoor, supply, exhaust, etc.)  | °C                                                          |
|                 | Filter Remaining (Device)       | Device filter life                                             | days                                                        |
|                 | Filter Remaining (Upstream)     | Upstream filter life                                           | days                                                        |
|                 | Operating Hours                 | Runtime tracking (fan, heat pump, heating elements)            | hours, counting up                                          |
|                 | Supply Air Fan Status           | Fan state                                                      | Disabled / Startup / Active / Standby / Error               |
|                 | Exhaust Air Fan Status          | Fan state                                                      | Disabled / Startup / Active / Standby / Error               |
|                 | Error Message                   | System error reporting                                         | `0` = no error, otherwise a code from `257`-`1284`                      |
|                 | Time Program Base Level         | Programmed base ventilation level                              | `0`-`4`                                                     |
|                 | Shock Ventilation Remaining     | Remaining boost mode time                                      | `0`-`60` minutes                                            |
|                 |                                 |                                                                |                                                             |
| **Binary**      | Door Open                       | Door open alarm                                                | Problem / OK                                                |
|                 | Device Filter Dirty             | Device filter replacement notification                         | Problem / OK                                                |
|                 | Upstream Filter Dirty           | Upstream filter replacement notification                       | Problem / OK                                                |
|                 | Emergency Mode                  | Emergency mode indicator                                       | Problem / OK                                                |
|                 | Outdoor Damper                  | Outdoor damper state                                           | Open / Closed                                               |
|                 | Fan Override                    | Fan override mode active                                       | On / Off                                                    |
|                 | Reheater Active (WGT)           | Reheater element status                                        | On / Off                                                    |
|                 | Preheater 1/2 Active (WGT)      | Preheater element status                                       | On / Off                                                    |
|                 |                                 |                                                                |                                                             |
| **Select**      | Operation Mode                  | Seasonal operating mode                                        | Off / Manual / Winter / Summer / Summer Exhaust             |
|                 | Manual Fan Speed                | Fan stage, or how the stage is chosen                          | Off / 1 / 2 / 3 / 4 / Automatic / Linear                    |
|                 | Heating/Cooling Function (WGT)  | What the heat pump is asked to do                              | Off / Heating / Cooling / Auto Outdoor Temp / Auto Digital Input |
|                 |                                 |                                                                |                                                             |
| **Number**      | Linear Fan Power                | Manual linear fan control                                      | `30`-`100` %, step `1`                                      |
|                 |                                 |                                                                |                                                             |
| **Switch**      | Shock Ventilation               | Temporary boost mode                                           | On / Off                                                    |
|                 | Heat Pump Heating (WGT)         | Enable/disable heat pump heating                               | On / Off                                                    |
|                 | Heat Pump Cooling (WGT)         | Enable/disable heat pump cooling                               | On / Off                                                    |
|                 | Auxiliary Heating System (WGT)  | Enable/disable auxiliary heating system-wide                   | On / Off                                                    |

<br><br>

### Per-Room Entities

Individual room controls (one set per configured room):

![Config](./docs/assets/controls-room-v1.png)

<br><br>

| Type            | Entity                           | Description                                        | States                                      |
|-----------------|----------------------------------|----------------------------------------------------|---------------------------------------------|
| **Sensor**      | Room Temperature                 | Current room temperature, one sensor per room      | °C                                          |
|                 |                                  |                                                    |                                             |
| **Climate**     | Room Climate (WGT)               | Room temperature control                           | `10`-`30` °C, step `0.5`; Heat / Fan only   |
|                 |                                  |                                                    |                                             |
| **Number**      | Room Base Temperature (WGT)      | Room baseline temperature setpoint                 | `10`-`30` °C, step `0.1`                    |
|                 |                                  |                                                    |                                             |
| **Binary**      | Auxiliary Heating Enabled (WGT)  | Room auxiliary heating enabled status              | On / Off                                    |
|                 | Auxiliary Heating Active (WGT)   | Room auxiliary heating active status               | Active / Inactive                           |
|                 |                                  |                                                    |                                             |
| **Switch**      | Auxiliary Heating (WGT)          | Enable/disable auxiliary heating for this room     | On / Off                                    |
|                 | Time Program Heating (WGT)       | Enable/disable time-programmed heating for room    | On / Off                                    |

> [!NOTE]
> Entities marked **(WGT)** are only available on WGT (heating) models. WRT models provide ventilation monitoring and control only.
>
> Room Temperature is a sensor on both models. On a WGT the room's climate entity reports the same reading, but only as an attribute — the sensor is what you can graph, put on a card, or feed to a helper.

<br><br>

## Troubleshooting

### Setup fails with "Failed to connect to the device"

The unit accepts only one Modbus TCP connection at a time. If anything else
holds one, such as a `modbus:` block in `configuration.yaml` or a test tool,
remove or stop it, and power-cycle the unit if the connection does not free up.

Also check that Modbus is enabled on the control panel and that the IP address
opens the unit's web interface in a browser.

### Changing the settings

To give the unit a new IP address, add a room you missed during setup, or
correct the device type or the ground heat exchanger, open the integration
under **Settings** → **Devices & Services** and choose **Reconfigure** from its
menu. The form holds the current settings. Entities, their history, and the
devices with their names and areas are kept.

What the new settings no longer cover is removed: the rooms beyond the new
number, and the heat pump or ground heat exchanger entities once that hardware
is no longer selected.

### Some entities stay unavailable

Firmware versions differ in which registers they serve. A register the unit
refuses is skipped, and its entity stays unavailable while the rest keep
working. The diagnostics download lists the skipped registers under
`unserved`.

Some units have had missing registers added by a firmware update from
Schwörer or Bauinfocenter, done remotely while online access is enabled on the
control panel. Reload the integration afterwards to pick them up.

### Logs

Enable debug logging by adding to `configuration.yaml`:

```yaml
logger:
  default: info
  logs:
    custom_components.schwoerer_lueftung: debug
```

<br><br>

## License

MIT License - see [LICENSE](LICENSE) file for details.

<br><br>

## Disclaimer

This is an unofficial integration and is not affiliated with or endorsed by Schwörer Haus KG.
