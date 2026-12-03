"""Config flow for Schwörer Lüftung integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import translation
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from modbus_connection import ModbusError, ModbusExceptionError, ModbusTcpParams

from .const import (
    CONF_DEVICE_TYPE,
    CONF_HAS_GROUND_HEAT_EXCHANGER,
    CONF_ROOMS,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_PORT,
    DEFAULT_UNIT_ID,
    DEVICE_TYPE_WGT,
    DEVICE_TYPE_WRT,
    DOMAIN,
    MODEL_WGT,
    MODEL_WRT,
)
from .device.components import Ventilation

_LOGGER = logging.getLogger(__name__)

# The block at 100-104 is the fan control every firmware serves. Reading the
# whole of Ventilation instead would fail the flow on a firmware that lacks one
# of its optional registers, which the device layer would otherwise skip.
PROBE_FIELDS = (
    "operation_mode",
    "fan_speed",
    "current_fan_level",
    "linear_fan_power",
    "fan_override",
)


async def async_probe(hass: HomeAssistant, host: str) -> None:
    """Check the device at ``host`` answers, before an entry is created or moved.

    The flow has no config entry to tie a connection to, so it borrows a unit
    for the duration of the context. A connection an entry already holds is
    shared and stays up; one opened here closes on exit.
    """
    params = ModbusTcpParams(host=host, port=DEFAULT_PORT)

    try:
        async with async_get_temporary_unit(hass, params, DEFAULT_UNIT_ID) as unit:
            probe = Ventilation(unit)
            probe.restrict_fields(PROBE_FIELDS)
            await probe.async_update()
    except ModbusExceptionError as err:
        # The device answered, so the link works; it refused the registers.
        _LOGGER.error("The device refused the probe read: %s", err)
        raise DeviceRefused from err
    except ModbusError as err:
        _LOGGER.error("Failed to reach the device: %s", err)
        raise CannotConnect from err
    except HomeAssistantError:
        # The device is already in use over different link settings.
        raise


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Check the device answers and return the new entry's title."""
    await async_probe(hass, data[CONF_HOST])

    return {"title": _title(data[CONF_DEVICE_TYPE], data[CONF_HOST])}


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _get_schema(self, defaults: dict[str, Any] | None = None) -> vol.Schema:
        """Build schema with translated device type options.

        ``defaults`` prefills the form; reconfiguring passes the entry's
        current settings, so a field left alone keeps its value.
        """
        defaults = defaults or {}
        translations = await translation.async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )

        wgt_key = (
            f"component.{DOMAIN}.selector.{CONF_DEVICE_TYPE}.options.{DEVICE_TYPE_WGT}"
        )
        wrt_key = (
            f"component.{DOMAIN}.selector.{CONF_DEVICE_TYPE}.options.{DEVICE_TYPE_WRT}"
        )

        wgt_label = translations.get(wgt_key, "WGT (with heating)")
        wrt_label = translations.get(wrt_key, "WRT (ventilation only)")

        host = (
            vol.Required(CONF_HOST, default=defaults[CONF_HOST])
            if CONF_HOST in defaults
            else vol.Required(CONF_HOST)
        )
        return vol.Schema(
            {
                host: str,
                vol.Required(
                    CONF_DEVICE_TYPE,
                    default=defaults.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=DEVICE_TYPE_WGT, label=wgt_label),
                            SelectOptionDict(value=DEVICE_TYPE_WRT, label=wrt_label),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_HAS_GROUND_HEAT_EXCHANGER,
                    default=defaults.get(CONF_HAS_GROUND_HEAT_EXCHANGER, False),
                ): bool,
                vol.Required(CONF_ROOMS, default=defaults.get(CONF_ROOMS, 1)): NumberSelector(
                    NumberSelectorConfig(
                        min=1,
                        max=17,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )

    async def _rooms(
        self, count: int, existing: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Rooms 1 to ``count``, keeping the entries of rooms that exist.

        A new room is named the way the room devices are, "Room 3" or "Raum 3"
        in the language Home Assistant runs in.
        """
        translations = await translation.async_get_translations(
            self.hass, self.hass.config.language, "entity", {DOMAIN}
        )
        room_key = f"component.{DOMAIN}.entity.device.room.name"
        room_prefix = translations.get(room_key, "Room")

        known = {room["number"]: room for room in existing}
        return [
            known.get(n, {"number": n, "name": f"{room_prefix} {n}"})
            for n in range(1, count + 1)
        ]

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                info = await validate_input(self.hass, user_input)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except DeviceRefused:
                errors["base"] = "device_refused"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(user_input[CONF_HOST])
                self._abort_if_unique_id_configured()

                data = {
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_DEVICE_TYPE: user_input[CONF_DEVICE_TYPE],
                    CONF_ROOMS: await self._rooms(int(user_input[CONF_ROOMS]), []),
                    CONF_HAS_GROUND_HEAT_EXCHANGER: user_input[
                        CONF_HAS_GROUND_HEAT_EXCHANGER
                    ],
                }

                return self.async_create_entry(title=info["title"], data=data)

        schema = await self._get_schema()
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None):
        """Change any setting of the entry, keeping its entities and history.

        Entities are keyed on the entry, so they survive as they are; the
        devices are keyed on the host and are moved along with it. Whatever the
        new settings no longer provide, rooms beyond the new count or the
        entities of hardware no longer selected, is removed after the reload.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST]
            old_host = entry.data[CONF_HOST]
            if host != old_host:
                await self.async_set_unique_id(host)
                self._abort_if_unique_id_configured()

            try:
                await async_probe(self.hass, host)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except DeviceRefused:
                errors["base"] = "device_refused"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                _move_devices(self.hass, entry, old_host, host)

                # A title the user renamed is theirs; only the generated one,
                # which carries the model and the address, follows the change.
                title = entry.title
                old_type = entry.data.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE)
                if title == _title(old_type, old_host):
                    title = _title(user_input[CONF_DEVICE_TYPE], host)

                self.hass.config_entries.async_update_entry(
                    entry,
                    unique_id=host,
                    title=title,
                    data={
                        **entry.data,
                        CONF_HOST: host,
                        CONF_DEVICE_TYPE: user_input[CONF_DEVICE_TYPE],
                        CONF_HAS_GROUND_HEAT_EXCHANGER: user_input[
                            CONF_HAS_GROUND_HEAT_EXCHANGER
                        ],
                        CONF_ROOMS: await self._rooms(
                            int(user_input[CONF_ROOMS]), entry.data.get(CONF_ROOMS, [])
                        ),
                    },
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                _remove_unprovided(self.hass, entry)
                return self.async_abort(reason="reconfigure_successful")

        current = {
            CONF_HOST: entry.data[CONF_HOST],
            CONF_DEVICE_TYPE: entry.data.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE),
            CONF_HAS_GROUND_HEAT_EXCHANGER: entry.data.get(
                CONF_HAS_GROUND_HEAT_EXCHANGER, False
            ),
            CONF_ROOMS: len(entry.data.get(CONF_ROOMS, [])) or 1,
        }
        schema = await self._get_schema(user_input or current)
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )


def _title(device_type: str, host: str) -> str:
    """The title an entry is created with."""
    model = MODEL_WGT if device_type == DEVICE_TYPE_WGT else MODEL_WRT
    return f"{model} {host}"


def _remove_unprovided(
    hass: HomeAssistant, entry: config_entries.ConfigEntry
) -> None:
    """Remove the entities and devices the reloaded entry no longer provides.

    Left alone they would stay as "no longer provided", stranded on a room
    device that no longer exists or a WRT that has no heat pump. Skipped when
    the reload did not get the entry running: then no platform said what it
    provides, and everything would look stale.
    """
    if entry.state is not config_entries.ConfigEntryState.LOADED:
        return
    coordinator = entry.runtime_data

    entities = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        if entity.unique_id not in coordinator.provided_unique_ids:
            entities.async_remove(entity.entity_id)

    # Removing a device takes its entities along, which settles the rooms.
    wanted = {coordinator.get_device_identifier()} | {
        coordinator.get_room_device_identifier(room["number"])
        for room in entry.data.get(CONF_ROOMS, [])
    }
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if not device.identifiers & wanted:
            devices.async_update_device(
                device.id, remove_config_entry_id=entry.entry_id
            )


def _move_devices(
    hass: HomeAssistant, entry: config_entries.ConfigEntry, old: str, new: str
) -> None:
    """Rewrite the entry's device identifiers from the old host to the new one.

    The main device is ``{host}:{port}`` and a room ``{host}:{port}#{n}``, see
    the coordinator. Left alone, the reload would register new devices and
    strand the old ones, along with any area or name the user gave them.
    """
    old_key = f"{old}:{DEFAULT_PORT}"
    new_key = f"{new}:{DEFAULT_PORT}"
    if old_key == new_key:
        return

    def moved(identifier: tuple[str, str]) -> tuple[str, str]:
        domain, key = identifier
        if domain == DOMAIN and (key == old_key or key.startswith(f"{old_key}#")):
            return domain, new_key + key.removeprefix(old_key)
        return identifier

    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        registry.async_update_device(
            device.id, new_identifiers={moved(i) for i in device.identifiers}
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class DeviceRefused(HomeAssistantError):
    """Error to indicate the device answered but refused the registers."""
