from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError

from .const import (
    CONF_DEVICE_TYPE,
    CONF_HAS_GROUND_HEAT_EXCHANGER,
    CONF_ROOMS,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEVICE_TYPE_WGT,
    DOMAIN,
    MANUFACTURER,
    MODEL_WGT,
    MODEL_WRT,
)
from .device import SchwoererDevice, UpdateReport
from .write_queue import WriteQueue

if TYPE_CHECKING:
    from modbus_connection.model import Component

_LOGGER = logging.getLogger(__name__)

type SchwoererConfigEntry = ConfigEntry[Coordinator]


class Coordinator(DataUpdateCoordinator[UpdateReport]):
    """Poll the device and hand the report to the entities.

    The data is the poll's :class:`UpdateReport` rather than a value map:
    entities read their values straight off the device's typed attributes and
    use the report only to decide whether their own sub-system answered.
    """

    _device: DeviceInfo | None = None
    _device_id: str | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SchwoererConfigEntry,
        device: SchwoererDevice,
    ) -> None:
        self._room_devices: dict[int, DeviceInfo] = {}
        self.device = device
        # Every entity the platforms create, enabled or not. Reconfiguring
        # removes the registry entries outside it, see config_flow.
        self.provided_unique_ids: set[str] = set()

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )

        self._failed: frozenset[str] = frozenset()

        # One lock for everything that talks to the device in bulk: a poll, a
        # diagnostics read, and a burst of queued writes. Without it the
        # scheduled poll can land in the middle of a burst and interleave its
        # block reads with the writes, which is what loses writes.
        self._io_lock = asyncio.Lock()

        # The worker is a background task of the config entry, so unloading
        # cancels it instead of waiting for a device that stopped answering.
        #
        # It starts on the next tick rather than eagerly: a consumer that
        # submits a bundle concurrently has all of it queued by then, so the
        # whole bundle coalesces and drains in one pass. An eager worker would
        # send the first value of the bundle before the rest had arrived.
        self._writes = WriteQueue(
            spawn=lambda coro: entry.async_create_background_task(
                hass, coro, f"{DOMAIN} write queue", eager_start=False
            ),
            refresh=self.async_request_refresh,
            lock=self._io_lock,
        )

    def has_heating(self) -> bool:
        return self.get_device_type() == DEVICE_TYPE_WGT

    def has_ground_heat_exchanger(self) -> bool:
        return self.config_entry.data.get(CONF_HAS_GROUND_HEAT_EXCHANGER, False)

    def get_device_type(self) -> str:
        return self.config_entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_WGT)

    ############################################################################
    # Writing

    async def async_write(self, component: Component, field: str, value: Any) -> None:
        """Queue one field write and wait until the device acknowledged it.

        The queue serializes and paces the writes, keeps only the newest value
        per field, and polls once after the whole burst rather than once per
        write. Readback and retry happen behind this call: a write the device
        acknowledges and then discards is logged and re-sent, not raised here.
        """
        try:
            await self._writes.async_write(component, field, value)
        except ModbusError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"field": field, "error": str(err)},
            ) from err

    async def async_read_raw(self) -> dict[str, dict[int, int | bool]]:
        """Read the raw register map, never while a poll or a burst runs."""
        async with self._io_lock:
            return await self.device.async_read_raw()

    async def async_wait_for_writes(self) -> None:
        """Wait until the queued writes have gone out and been verified."""
        await self._writes.async_join()

    ############################################################################
    # Device registry

    def register_device(self) -> str:
        """Register the main device and return its device registry id.

        Room devices hang off the main one by that id. The identifier tuple
        cannot serve: it is not unique across config entries, which is why
        `via_device` is deprecated in 2026.9 for removal in 2027.8.
        """
        registry = device_registry.async_get(self.hass)
        if hasattr(registry, "async_get_or_create_from_info"):
            entry = registry.async_get_or_create_from_info(
                config_entry_id=self.config_entry.entry_id,
                device_info=self.get_device(),
            )
        else:
            # Home Assistant before 2026.11, where DeviceInfo is a dict.
            # Unpacking it is deprecated from 2026.11 on, see docs/todo.md.
            entry = registry.async_get_or_create(
                config_entry_id=self.config_entry.entry_id, **self.get_device()
            )
        self._device_id = entry.id
        return self._device_id

    def get_device_id(self) -> str:
        """The main device's registry id, registering it if setup has not.

        Setup registers the device before the platforms are forwarded, so the
        id is normally cached by the time a room device is built. Registering
        is idempotent, so asking again costs nothing and keeps the link from
        depending on that order.
        """
        return (
            self._device_id if self._device_id is not None else self.register_device()
        )

    def get_device_identifier(self) -> tuple[str, str]:
        return (
            DOMAIN,
            f"{self.config_entry.data[CONF_HOST]}:{DEFAULT_PORT}",
        )

    def get_room_device_identifier(self, room_number: int) -> tuple[str, str]:
        return (
            DOMAIN,
            f"{self.config_entry.data[CONF_HOST]}:{DEFAULT_PORT}#{room_number}",
        )

    def get_device(self) -> DeviceInfo:
        if self._device is None:
            model = (
                MODEL_WGT if self.get_device_type() == DEVICE_TYPE_WGT else MODEL_WRT
            )
            self._device = DeviceInfo(
                identifiers={self.get_device_identifier()},
                name=model,
                manufacturer=MANUFACTURER,
                model=model,
            )

        return self._device

    def get_room(self, number: int) -> dict[str, Any] | None:
        rooms = self.config_entry.data.get(CONF_ROOMS, [])
        return next((room for room in rooms if room["number"] == number), None)

    def get_room_name(self, number: int) -> str | None:
        room = self.get_room(number)
        if room is not None:
            return room.get("name")
        return f"Room {number}"

    def get_room_device(self, room_number: int) -> DeviceInfo:
        if room_number not in self._room_devices:
            room_name = self.get_room_name(room_number)
            model = (
                MODEL_WGT if self.get_device_type() == DEVICE_TYPE_WGT else MODEL_WRT
            )

            self._room_devices[room_number] = DeviceInfo(
                identifiers={self.get_room_device_identifier(room_number)},
                name=f"{model} - {room_name}",
                manufacturer=MANUFACTURER,
                model=f"{model} - {room_name}",
                via_device_id=self.get_device_id(),
            )

        return self._room_devices[room_number]

    ############################################################################
    # Polling

    async def _async_update_data(self) -> UpdateReport:
        try:
            async with self._io_lock:
                report = await self.device.async_update()
        except ModbusError as err:
            raise UpdateFailed(f"Error communicating with device: {err}") from err

        if not report.updated:
            errors = list(report.failed.values())
            raise UpdateFailed(
                f"No sub-system answered: {errors[0]}"
            ) from ExceptionGroup("every sub-system failed", errors)

        # Log a sub-system the first time it starts failing, not on every poll.
        for name in sorted(report.failed.keys() - self._failed):
            _LOGGER.warning("Failed to fetch %s: %s", name, report.failed[name])
        self._failed = frozenset(report.failed)

        return report
