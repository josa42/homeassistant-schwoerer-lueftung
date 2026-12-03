"""Tests for the mock WGT in scripts/, read over TCP by the real device layer.

The mock is only worth trying the integration on while the integration reads it
the way it reads the hardware, so these go through a real connection rather
than calling the mock directly.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
from modbus_connection import (
    IllegalDataAddressError,
    IllegalDataValueError,
    IllegalFunctionError,
    ModbusTcpParams,
    ModbusUnit,
)
from modbus_connection.tmodbus import ModbusConnection

from custom_components.schwoerer_lueftung.device import SchwoererDevice
from custom_components.schwoerer_lueftung.device.components import Room, Ventilation
from scripts.mock_wgt import MockServer, MockWgt, build_device

# The Home Assistant test plugin blocks sockets; these need a local one.
pytestmark = pytest.mark.usefixtures("socket_enabled")


@asynccontextmanager
async def serving(device: MockWgt) -> AsyncIterator[Callable[[], ModbusConnection]]:
    """Serve ``device`` on a free local port, handing out connections to it."""
    mock = MockServer(device)
    server = await asyncio.start_server(mock.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    connections: list[ModbusConnection] = []

    def connect() -> ModbusConnection:
        connection = ModbusConnection(
            ModbusTcpParams(host="127.0.0.1", port=port), timeout=0.5
        )
        connections.append(connection)
        return connection

    try:
        yield connect
    finally:
        for connection in connections:
            await connection.close()
        server.close()
        await server.wait_closed()


@asynccontextmanager
async def unit_of(device: MockWgt) -> AsyncIterator[ModbusUnit]:
    async with serving(device) as connect:
        connection = connect()
        await connection.connect()
        yield connection.for_unit(1)


async def test_device_layer_reads_every_subsystem() -> None:
    """A full WGT poll lands without a refused or failed sub-system."""
    async with unit_of(build_device()) as unit:
        device = SchwoererDevice(
            unit,
            has_heating=True,
            has_ground_heat_exchanger=True,
            room_numbers=list(range(1, 18)),
        )
        report = await device.async_update()

    assert report.failed == {}
    assert device.unserved == []
    assert device.clock.datetime is not None
    assert device.rooms[17].current_temperature is not None


async def test_wrt_refuses_the_heating_registers() -> None:
    """A WRT set up as a WGT loses the heat pump fields and keeps the rest."""
    async with unit_of(build_device(model="wrt")) as unit:
        device = SchwoererDevice(
            unit, has_heating=True, has_ground_heat_exchanger=True, room_numbers=[1]
        )
        report = await device.async_update()

    assert report.failed == {}
    assert {u.address for u in device.unserved} == {
        114, 116, 201, 202, 203, 206, 207, 230, 231, 232, 234,
        805, 806, 809, 810, 400, 420, 440, 460, 500,
    }
    assert device.rooms[1].current_temperature is not None


async def test_refused_addresses_are_dropped_as_unserved() -> None:
    """A firmware without T9 costs the integration that field only."""
    async with unit_of(build_device(refuse={208})) as unit:
        device = SchwoererDevice(
            unit, has_heating=True, has_ground_heat_exchanger=True, room_numbers=[1]
        )
        report = await device.async_update()

    assert report.failed == {}
    assert [u.address for u in device.unserved] == [208]


async def test_written_fan_level_drives_the_fans() -> None:
    async with unit_of(build_device()) as unit:
        ventilation = Ventilation(unit)
        await ventilation.write("operation_mode", 1)
        await ventilation.write("fan_speed", 4)
        await ventilation.async_update()

    assert ventilation.current_fan_level == 4
    assert ventilation.current_supply_air_flow == 100


async def test_shock_ventilation_counts_down() -> None:
    device = build_device()
    async with unit_of(device) as unit:
        ventilation = Ventilation(unit)
        await ventilation.write("shock_ventilation", 1)
        device.tick(29 * 60)
        await ventilation.async_update()
        assert ventilation.shock_ventilation_remaining == 1
        assert ventilation.current_fan_level == 4

        device.tick(60)
        await ventilation.async_update()

    assert ventilation.shock_ventilation == 0
    assert ventilation.shock_ventilation_remaining == 0


async def test_rooms_warm_towards_their_setpoint() -> None:
    device = build_device(values={360: 190})
    async with unit_of(device) as unit:
        room = Room(unit, index=1)
        await room.write("target_temperature", 20.0)
        device.tick(3600)
        await room.async_update()

    assert room.current_temperature == 20.0


async def test_out_of_range_write_is_refused() -> None:
    async with unit_of(build_device()) as unit:
        with pytest.raises(IllegalDataValueError):
            await unit.write_registers(103, [10])


async def test_read_only_write_is_refused() -> None:
    async with unit_of(build_device()) as unit:
        with pytest.raises(IllegalDataAddressError):
            await unit.write_registers(102, [1])


async def test_single_register_write_is_refused() -> None:
    async with unit_of(build_device()) as unit:
        with pytest.raises(IllegalFunctionError):
            await unit.write_register(101, 1)


async def test_block_across_a_gap_is_refused() -> None:
    """100-112 bridges the unimplemented 105-109, as on the hardware."""
    async with unit_of(build_device()) as unit:
        with pytest.raises(IllegalDataAddressError):
            await unit.read_holding_registers(100, 13)


async def test_second_session_is_left_hanging() -> None:
    async with serving(build_device()) as connect:
        first = connect()
        await first.connect()
        await first.for_unit(1).read_holding_registers(100, 1)

        second = connect()
        await second.connect()
        with pytest.raises(Exception, match="(?i)time"):
            await second.for_unit(1).read_holding_registers(100, 1)
