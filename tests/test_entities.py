"""Entity-level tests.

The unique_id cases are the important ones. Entities carry their history on
their unique_id, so an id that shifts in the 2.0 rewrite silently orphans a
user's statistics, customisations and automations. The expected values below
were taken from the pre-2.0 code, where they were built as
``f"{entry_id}_{REG_KEYS[address]}"``.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from modbus_connection import IllegalDataAddressError, ServerDeviceFailureError
from modbus_connection.mock import MockModbusUnit
from pytest_homeassistant_custom_component.common import MockConfigEntry

# key -> the unique_id suffix the 1.x code produced. Room entities appended the
# room number to the register's key; the climate entity had its own scheme.
EXPECTED_UNIQUE_ID_SUFFIXES = {
    "sensor.current_fan_level": "current_fan_level",
    "sensor.temperature_t10_outdoor": "temperature_t10_outdoor",
    "sensor.error_message": "error_message",
    "sensor.heat_pump_status": "heat_pump_status",
    "binary_sensor.fan_override": "fan_override",
    "binary_sensor.alarm_door_open": "alarm_door_open",
    "select.operation_mode": "operation_mode",
    "select.fan_speed": "fan_speed",
    "switch.shock_ventilation": "shock_ventilation",
}


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def unique_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    registry = er.async_get(hass)
    return {
        er_entry.unique_id
        for er_entry in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


async def test_global_unique_ids_are_unchanged(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    await setup_entry(hass, wgt_entry)

    ids = unique_ids(hass, wgt_entry)
    for suffix in EXPECTED_UNIQUE_ID_SUFFIXES.values():
        assert f"{wgt_entry.entry_id}_{suffix}" in ids


@pytest.mark.parametrize(
    "suffix",
    [
        "base_temperature_room_1",
        "auxiliary_heating_enabled_room_2",
        "auxiliary_heating_active_room_1",
        "scheduled_heating_enabled_room_2",
    ],
)
async def test_room_unique_ids_are_unchanged(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry, suffix: str
) -> None:
    """1.x built these from REG_KEYS[base + (n - 1)], e.g. base_temperature_room_2."""
    await setup_entry(hass, wgt_entry)

    assert f"{wgt_entry.entry_id}_{suffix}" in unique_ids(hass, wgt_entry)


@pytest.mark.parametrize(
    "suffix", ["current_temperature_room_1", "current_temperature_room_2"]
)
async def test_wrt_room_temperature_unique_ids_are_unchanged(
    hass: HomeAssistant, mock_modbus, wrt_entry: MockConfigEntry, suffix: str
) -> None:
    """A WRT has carried this id since 1.x, so it must not shift."""
    await setup_entry(hass, wrt_entry)

    assert f"{wrt_entry.entry_id}_{suffix}" in unique_ids(hass, wrt_entry)


async def test_room_climate_keeps_its_own_unique_id(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    """The climate entity predates the shared scheme and must keep its own."""
    await setup_entry(hass, wgt_entry)

    ids = unique_ids(hass, wgt_entry)
    assert f"{wgt_entry.entry_id}_room_1_climate" in ids
    assert f"{wgt_entry.entry_id}_room_2_climate" in ids


async def test_translation_keys_are_unchanged(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    """Room entities key off the field name with `_room` appended, as before."""
    await setup_entry(hass, wgt_entry)

    registry = er.async_get(hass)
    entries = {
        e.unique_id: e
        for e in er.async_entries_for_config_entry(registry, wgt_entry.entry_id)
    }

    room = entries[f"{wgt_entry.entry_id}_base_temperature_room_1"]
    assert room.translation_key == "base_temperature_room"

    fan = entries[f"{wgt_entry.entry_id}_current_fan_level"]
    assert fan.translation_key == "current_fan_level"

    climate = entries[f"{wgt_entry.entry_id}_room_1_climate"]
    assert climate.translation_key == "climate_room"


async def test_values_and_attributes(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    await setup_entry(hass, wgt_entry)

    outdoor = hass.states.get("sensor.wgt_t10_aussen") or _by_unique_id(
        hass, wgt_entry, "temperature_t10_outdoor"
    )
    assert outdoor is not None
    assert float(outdoor.state) == 7.8
    assert outdoor.attributes["entity_type"] == "temperature_t10_outdoor"
    # Dropped in 2.0: the diagnostics download carries the undecoded map.
    assert "raw_value" not in outdoor.attributes

    heat_pump = _by_unique_id(hass, wgt_entry, "heat_pump_status")
    assert heat_pump is not None
    assert heat_pump.state == "heating"


async def test_room_attributes_carry_the_room_number(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    await setup_entry(hass, wgt_entry)

    state = _by_unique_id(hass, wgt_entry, "auxiliary_heating_active_room_2")
    assert state is not None
    assert state.attributes["room_number"] == 2
    assert state.attributes["entity_type"] == "auxiliary_heating_active_room"


async def test_entities_go_unavailable_only_with_their_own_subsystem(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
) -> None:
    """A refused heat pump takes down the heating entities and nothing else."""
    await setup_entry(hass, wgt_entry)

    for address in (114, 115, 116):
        unit.fail_read(address, IllegalDataAddressError(2))

    await wgt_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert _by_unique_id(hass, wgt_entry, "heat_pump_status").state == "unavailable"
    assert _by_unique_id(hass, wgt_entry, "current_fan_level").state != "unavailable"
    assert (
        _by_unique_id(hass, wgt_entry, "temperature_t10_outdoor").state != "unavailable"
    )


async def test_a_register_the_firmware_lacks_leaves_its_neighbours_up(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
) -> None:
    for address in range(142, 146):
        unit.fail_read(address, IllegalDataAddressError(2))

    await setup_entry(hass, wgt_entry)

    state = _by_unique_id(hass, wgt_entry, "current_supply_air_flow")
    assert state.state == "unavailable"
    assert _by_unique_id(hass, wgt_entry, "time_program_fan_level").state == "2"
    assert _by_unique_id(hass, wgt_entry, "current_fan_level").state != "unavailable"


async def test_an_unknown_code_shows_as_unknown_and_is_logged_once(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    unit.holding[114] = 7  # not in the datasheet's heat pump status table
    await setup_entry(hass, wgt_entry)

    await wgt_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert _by_unique_id(hass, wgt_entry, "heat_pump_status").state == "unknown"
    assert caplog.text.count("heat_pump_status reported 7") == 1


async def test_the_heat_pump_reports_32_while_it_stops(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    unit.holding[114] = 32  # not in the datasheet, seen at the end of every heating run
    await setup_entry(hass, wgt_entry)

    await wgt_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert _by_unique_id(hass, wgt_entry, "heat_pump_status").state == "stopping"
    assert "heat_pump_status reported 32" not in caplog.text


@pytest.mark.parametrize(
    ("code", "state"), [(36, "defrost_starting"), (37, "defrosting")]
)
async def test_the_heat_pump_reports_36_and_37_while_it_defrosts(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    code: int,
    state: str,
) -> None:
    unit.holding[114] = code  # not in the datasheet, seen while defrosting
    await setup_entry(hass, wgt_entry)

    await wgt_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert _by_unique_id(hass, wgt_entry, "heat_pump_status").state == state
    assert f"heat_pump_status reported {code}" not in caplog.text


async def _enable(hass: HomeAssistant, entry: MockConfigEntry, *suffixes: str) -> None:
    """Turn entities on the way the entity page does, then reload."""
    registry = er.async_get(hass)
    wanted = {f"{entry.entry_id}_{s}" for s in suffixes}
    for er_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if er_entry.unique_id in wanted:
            registry.async_update_entity(er_entry.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def _by_unique_id(hass: HomeAssistant, entry: MockConfigEntry, suffix: str):
    """Look a state up by the unique_id suffix, not by a guessed entity_id."""
    registry = er.async_get(hass)
    for er_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if er_entry.unique_id == f"{entry.entry_id}_{suffix}":
            return hass.states.get(er_entry.entity_id)
    return None


async def test_undocumented_sensors_render(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    """T9 and the device clock, which ship disabled, produce sane states.

    Enabled the way a user would: switch them on in the entity page, which
    reloads the entry.
    """
    await setup_entry(hass, wgt_entry)
    await _enable(hass, wgt_entry, "temperature_t9", "device_clock")

    t9 = _by_unique_id(hass, wgt_entry, "temperature_t9")
    assert t9 is not None
    assert float(t9.state) == 25.9
    assert t9.attributes["entity_type"] == "temperature_t9"

    clock = _by_unique_id(hass, wgt_entry, "device_clock")
    assert clock is not None
    # A timestamp sensor renders as an ISO string, serialized to UTC. The unit
    # keeps local time with no zone, so it is read as Home Assistant's - the
    # comparison is between instants, not wall clocks.
    parsed = datetime.fromisoformat(clock.state)
    assert parsed.tzinfo is not None
    assert parsed == datetime(2026, 9, 7, 12, 21, 32, tzinfo=dt_util.DEFAULT_TIME_ZONE)


async def test_clock_is_diagnostic_and_off_by_default(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    """Undocumented extras must not clutter a fresh install."""
    await setup_entry(hass, wgt_entry)

    registry = er.async_get(hass)
    entries = {
        e.unique_id: e
        for e in er.async_entries_for_config_entry(registry, wgt_entry.entry_id)
    }
    clock = entries[f"{wgt_entry.entry_id}_device_clock"]
    assert clock.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert clock.entity_category is EntityCategory.DIAGNOSTIC
    assert entries[f"{wgt_entry.entry_id}_temperature_t9"].disabled_by is not None


async def test_every_room_gets_a_temperature_sensor(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    """A WGT gets one too, not just a WRT.

    The climate entity carries the same reading, but only as an attribute -
    which cannot be graphed or fed to a helper without a template.
    """
    await setup_entry(hass, wgt_entry)

    ids = unique_ids(hass, wgt_entry)
    for number in (1, 2):
        assert f"{wgt_entry.entry_id}_current_temperature_room_{number}" in ids

    state = _by_unique_id(hass, wgt_entry, "current_temperature_room_1")
    assert state is not None
    assert float(state.state) == 21.0
    assert state.attributes["room_number"] == 1


async def test_the_room_climate_reports_its_temperatures(
    hass: HomeAssistant, mock_modbus, wgt_entry: MockConfigEntry
) -> None:
    """Through the native members from 2026.11 on, the old ones before."""
    await setup_entry(hass, wgt_entry)

    state = _by_unique_id(hass, wgt_entry, "room_1_climate")
    assert state is not None
    assert state.attributes["current_temperature"] == 21.0
    assert state.attributes["temperature"] == 22.0


async def test_the_room_sensor_costs_no_extra_reads(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
) -> None:
    """It reads a register the Room component already polls for the climate."""
    await setup_entry(hass, wgt_entry)

    unit.read_events.clear()
    await wgt_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    # Two rooms, six fields each, pooled into one block per field.
    room_reads = [e for e in unit.read_events if 360 <= e.address <= 516]
    assert len(room_reads) == 6
    assert all(event.count == 2 for event in room_reads)


def _entity_id(hass: HomeAssistant, entry: MockConfigEntry, suffix: str) -> str:
    """The entity_id behind a unique_id suffix, for a service call."""
    registry = er.async_get(hass)
    for er_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if er_entry.unique_id == f"{entry.entry_id}_{suffix}":
            return er_entry.entity_id
    raise AssertionError(f"no entity for {suffix}")


async def test_a_switch_writes_its_register(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    instant_writes: None,
) -> None:
    """Turning a switch on writes 1 to its register, once."""
    await setup_entry(hass, wgt_entry)

    written = []
    unit.on_write(written.append)

    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": _entity_id(hass, wgt_entry, "shock_ventilation")},
        blocking=True,
    )
    await wgt_entry.runtime_data.async_wait_for_writes()

    assert [(event.address, event.values) for event in written] == [(111, [1])]


async def test_a_number_writes_its_register(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    instant_writes: None,
) -> None:
    """A room setpoint goes out in tenths of a degree, as one FC16 write."""
    await setup_entry(hass, wgt_entry)

    written = []
    unit.on_write(written.append)

    await hass.services.async_call(
        "number",
        "set_value",
        {
            "entity_id": _entity_id(hass, wgt_entry, "base_temperature_room_2"),
            "value": 21.5,
        },
        blocking=True,
    )
    await wgt_entry.runtime_data.async_wait_for_writes()

    # Room 2's base temperature is 420 + 1, and 21.5 degrees is 215 tenths.
    assert [(event.address, event.values) for event in written] == [(421, [215])]
    assert written[0].function_code == 0x10


async def test_a_select_writes_the_option_it_maps_to(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    instant_writes: None,
) -> None:
    await setup_entry(hass, wgt_entry)

    entity_id = _entity_id(hass, wgt_entry, "fan_speed")
    option = hass.states.get(entity_id).attributes["options"][1]

    written = []
    unit.on_write(written.append)

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": option},
        blocking=True,
    )
    await wgt_entry.runtime_data.async_wait_for_writes()

    assert [event.address for event in written] == [101]


async def test_a_write_keeps_the_context_that_asked_for_it(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    instant_writes: None,
    freezer,
) -> None:
    """The state the device reads back is attributed to the call that wrote it.

    Home Assistant credits a state change to a call for five seconds. The device
    reads a write back and is polled after that, which on a busy bus takes
    longer, and the logbook then says nobody changed it.
    """
    await setup_entry(hass, wgt_entry)
    entity_id = _entity_id(hass, wgt_entry, "room_1_climate")
    assert hass.states.get(entity_id).state == "heat"

    context = Context()
    task = hass.async_create_task(
        hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": entity_id, "hvac_mode": "fan_only"},
            blocking=True,
            context=context,
        )
    )
    # The bus is busy: by the time the device reports, the call is old.
    freezer.tick(10)
    await task
    await wgt_entry.runtime_data.async_wait_for_writes()
    await hass.async_block_till_done()

    state = hass.states.get(entity_id)
    assert state.state == "fan_only"
    assert state.context.id == context.id


async def test_a_write_that_failed_claims_nothing(
    hass: HomeAssistant,
    mock_modbus,
    unit: MockModbusUnit,
    wgt_entry: MockConfigEntry,
    instant_writes: None,
    freezer,
) -> None:
    """The value set at the panel afterwards is the panel's, not the call's."""
    await setup_entry(hass, wgt_entry)
    entity_id = _entity_id(hass, wgt_entry, "room_1_climate")

    unit.fail_write(440, ServerDeviceFailureError(4))
    context = Context()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": entity_id, "hvac_mode": "fan_only"},
            blocking=True,
            context=context,
        )
    unit.fail_write(440, None)

    freezer.tick(10)
    unit.holding[440] = 0
    await wgt_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(entity_id)
    assert state.state == "fan_only"
    assert state.context.id != context.id
