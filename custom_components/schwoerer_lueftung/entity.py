"""Entity base classes shared by every platform.

An entity names the sub-system it belongs to and the device field it reads.
The sub-system name is also the name the poll's :class:`UpdateReport` uses, so
an entity whose sub-system did not answer goes unavailable while the rest stay
up.

Identity is load-bearing. ``unique_id`` and ``translation_key`` are derived
from ``description.key`` exactly the way the pre-2.0 code derived them from
``REG_KEYS``, so entities keep their history across the upgrade:

- global: ``{entry_id}_{key}``, translation key ``{key}``
- room:   ``{entry_id}_{key}_room_{n}``, translation key ``{key}_room``
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.core import Context, callback
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import Coordinator

if TYPE_CHECKING:
    from modbus_connection.model import Component

_LOGGER = logging.getLogger(__name__)

# The sub-system every room entity reports under. Rooms are polled as one
# component group, so they share a single report name.
ROOMS = "rooms"

# How long a write waits for the device to report its value before the context
# it was asked under is let go. The readback and the poll after a burst take
# seconds; a value that never shows up was not taken, and whatever changes the
# field later is not this write.
WRITE_CONTEXT_FOR = 120.0


@dataclass(frozen=True, kw_only=True)
class SchwoererEntityDescription(EntityDescription):
    """Describe an entity backed by one field of one device sub-system."""

    subsystem: str
    """Attribute on the device, and the name it reports under."""

    field: str | None = None
    """Device field to read and write. Defaults to ``key``."""

    value_fn: Callable[[Any], Any] | None = None
    """Maps the field value to the entity's value. Defaults to identity."""


class SchwoererEntity(CoordinatorEntity[Coordinator]):
    """An entity reading one field off the device."""

    _attr_has_entity_name = True
    entity_description: SchwoererEntityDescription

    def __init__(
        self,
        coordinator: Coordinator,
        description: SchwoererEntityDescription,
        room_number: int | None = None,
        *,
        unique_id: str | None = None,
    ) -> None:
        super().__init__(coordinator)

        self.entity_description = description
        self._room_number = room_number
        self._unknown_codes: set[int] = set()
        # Per field written: the value, the context it was asked under, and
        # until when to wait for it. See _handle_coordinator_update.
        self._written: dict[str, tuple[Any, Context, float]] = {}

        entry = coordinator.config_entry

        if room_number is None:
            self._attr_unique_id = f"{entry.entry_id}_{description.key}"
            self._attr_translation_key = description.key
            self._attr_device_info = coordinator.get_device()
        else:
            self._attr_unique_id = (
                f"{entry.entry_id}_{description.key}_room_{room_number}"
            )
            self._attr_translation_key = f"{description.key}_room"
            self._attr_device_info = coordinator.get_room_device(room_number)
        if unique_id is not None:
            self._attr_unique_id = unique_id
        coordinator.provided_unique_ids.add(self._attr_unique_id)

        # Whether an entity starts enabled is the description's call. Home
        # Assistant applies this only when the entity is first registered, so
        # there is nothing here for a user preference to usefully hook into -
        # enabling entities later is the entity page's job.
        self._attr_entity_registry_enabled_default = (
            description.entity_registry_enabled_default
        )

    @property
    def _component(self) -> Component | None:
        """The device sub-system this entity reads, if the device has it."""
        if self.entity_description.subsystem == ROOMS:
            assert self._room_number is not None
            return self.coordinator.device.room(self._room_number)
        return getattr(self.coordinator.device, self.entity_description.subsystem)

    @property
    def _field(self) -> str:
        return self.entity_description.field or self.entity_description.key

    @property
    def _value(self) -> Any:
        """The entity's value, or None if the field has not been read."""
        component = self._component
        if component is None:
            return None

        value = getattr(component, self._field)
        if value is None or self.entity_description.value_fn is None:
            return value
        return self.entity_description.value_fn(value)

    def _option(self, options: Mapping[int, str], value: int) -> str | None:
        """The state string for a coded value, or None for a code we lack.

        The register tables come from the datasheet, and a firmware may report
        a code it does not list. That shows as unknown, and is logged once per
        code so it can be reported and added rather than going unnoticed.
        """
        option = options.get(value)
        if option is None and value not in self._unknown_codes:
            self._unknown_codes.add(value)
            _LOGGER.warning(
                "%s reported %s, which is not a known value; showing it as "
                "unknown. Please report it at "
                "https://github.com/josa42/homeassistant-schwoerer-lueftung/issues",
                self._field,
                value,
            )
        return option

    @property
    def available(self) -> bool:
        """Available while this entity's own sub-system keeps answering.

        A sub-system the device refuses fails alone, so the entities that do
        not depend on it stay up. A field the device turned out not to serve
        is dropped from its component's reads, and its entity stays
        unavailable. A value derived in code, like the clock's ``datetime``,
        is not a declared field and is not affected.
        """
        component = self._component
        dropped = (
            component is not None
            and self._field in component.declared_fields
            and self._field not in component.resolved_fields
        )
        return (
            super().available
            and self.entity_description.subsystem in self.coordinator.data.updated
            and not dropped
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes: dict[str, Any] = {"entity_type": self._attr_translation_key}
        if self._room_number is not None:
            attributes["room_number"] = self._room_number
        return attributes

    async def _async_write(self, value: Any) -> None:
        """Write the entity's field back to the device."""
        await self._async_write_field(self._field, value)

    async def _async_write_field(self, field: str, value: Any) -> None:
        """Write one field of this entity's sub-system, keeping who asked."""
        component = self._component
        if component is None:
            return
        claim = None
        if self._context is not None:
            claim = (value, self._context, time.monotonic() + WRITE_CONTEXT_FOR)
            self._written[field] = claim
        try:
            await self.coordinator.async_write(component, field, value)
        except Exception:
            # Not taken, so whatever sets the field next is not this call. A
            # newer write may have replaced the claim already, and keeps it.
            if claim is not None and self._written.get(field) is claim:
                del self._written[field]
            raise

    @callback
    def _handle_coordinator_update(self) -> None:
        """Attribute the state that shows a write to the call that wrote it.

        Home Assistant credits a state change to the call before it for five
        seconds. The device reports a write once it has been read back and the
        burst has been polled, which on a busy bus takes longer, and the
        logbook then says nothing caused the change. So the context is held
        until the device reports the value it was asked for.
        """
        now = time.monotonic()
        component = self._component
        for field, (value, context, until) in list(self._written.items()):
            if now > until:
                del self._written[field]
            elif component is not None and _same(getattr(component, field), value):
                del self._written[field]
                self.async_set_context(context)
        super()._handle_coordinator_update()


def _same(reported: Any, written: Any) -> bool:
    """Whether the device reports the value written, to its tenth of a degree."""
    if isinstance(reported, float) or isinstance(written, float):
        try:
            return abs(float(reported) - float(written)) < 0.05
        except (TypeError, ValueError):
            return False
    return reported == written
