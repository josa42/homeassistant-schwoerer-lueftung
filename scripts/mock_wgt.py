#!/usr/bin/env python3
"""A mock Schwörer WGT that speaks Modbus TCP, to try the integration on.

Serves the register map from docs/registers.md on one port and simulates
enough of the unit to make the entities move: the fan follows the mode and
level written to it, shock ventilation counts down, rooms warm up towards
their setpoints while the heat pump runs, and the clock tracks the wall clock.

It copies what the real controller does where that is known:

- A read refuses with Illegal Data Address as soon as its block touches an
  address the unit does not implement, as in ADR 0002.
- Writes go through Write Multiple Registers (FC16). Write Single Register
  (FC06) is refused, as the pre-2.0 client claimed the device does.
- One session at a time. A second client is accepted but never answered, so it
  sees timeouts the way it would on the real unit.

Where the real behaviour is not known, the mock picks something plausible:
a write to a read-only register is refused with Illegal Data Address, a value
out of range with Illegal Data Value, and shock ventilation runs for 30 minutes.

`make dev-up` starts it next to the dev instance of Home Assistant; add the
integration there with the host `host.docker.internal`. Options go in
`MOCK_WGT_ARGS`, for example `MOCK_WGT_ARGS="--model wrt --set 240=3" make
dev-up`; `--help` lists them. Outside Docker it runs as
`python3 scripts/mock_wgt.py`.

The integration always connects to port 502, so that is the default here.
Standard library only, so it runs with any Python 3.12 or later.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import struct
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_LOGGER = logging.getLogger("mock_wgt")

ROOM_COUNT = 17

# Modbus exception codes.
ILLEGAL_FUNCTION = 1
ILLEGAL_DATA_ADDRESS = 2
ILLEGAL_DATA_VALUE = 3

READ_HOLDING_REGISTERS = 3
WRITE_MULTIPLE_REGISTERS = 16

# The most registers one request may read, by the Modbus specification.
MAX_READ_COUNT = 125

SHOCK_VENTILATION_MINUTES = 30

# Air flow in percent for each fan level, and fan speed per percent of flow.
LEVEL_FLOW = {0: 0, 1: 30, 2: 50, 3: 70, 4: 100}
RPM_PER_PERCENT = 24

# How fast a room changes temperature, in °C per hour.
HEATING_RATE = 1.0
AUXILIARY_HEATING_RATE = 0.5
LOSS_RATE = 0.3

# Values a unit that has run for a few years might read. Temperatures are
# tenths of a degree; the ones the simulation drives are overwritten on the
# first tick.
INITIAL_REGISTERS: dict[int, int] = {
    # Fan control and air path
    100: 2,
    101: 2,
    102: 2,
    103: 60,
    104: 0,
    110: 2,
    111: 0,
    112: 0,
    114: 0,
    116: 0,
    117: 2,
    118: 2,
    121: 0,
    123: 0,
    131: 1,
    133: 0,
    140: 2,
    141: 1,
    142: 50,
    143: 50,
    144: 1200,
    145: 1200,
    # Temperatures T1-T10
    200: 95,
    201: 100,
    202: 180,
    203: 205,
    204: 215,
    205: 150,
    206: 35,
    207: 420,
    208: 198,
    209: 78,
    # Heating and cooling
    230: 1,
    231: 1,
    232: 0,
    234: 1,
    # Alarms
    240: 0,
    242: 0,
    243: 0,
    244: 0,
    245: 0,
    246: 0,
    247: 0,
    248: 0,
    250: 0,
    251: 0,
    252: 0,
    253: 0,
    254: 0,
    # Filter days remaining
    263: 120,
    265: 45,
    # Undocumented, at the values docs/registers.md observed
    320: 9,
    321: 14,
    322: 7,
    323: 1,
    324: 5,
    325: 4,
    343: 1,
    344: 1,
    345: 1,
    480: 7,
    481: 3,
    482: 8,
    483: 8,
    484: 3,
    485: 11,
    # Clock, set from the wall clock on every tick
    620: 2026,
    621: 1,
    622: 1,
    623: 0,
    624: 0,
    625: 0,
    # Operating hours
    800: 12000,
    801: 3000,
    802: 4000,
    803: 2500,
    804: 500,
    805: 6000,
    806: 900,
    809: 300,
    810: 150,
    813: 800,
}

for _room in range(ROOM_COUNT):
    INITIAL_REGISTERS[360 + _room] = 205
    INITIAL_REGISTERS[400 + _room] = 215
    INITIAL_REGISTERS[420 + _room] = 200
    INITIAL_REGISTERS[440 + _room] = 1
    INITIAL_REGISTERS[460 + _room] = 0
    INITIAL_REGISTERS[500 + _room] = 1

# Registers that belong to the heat pump, which a WRT does not have.
HEATING_REGISTERS = {114, 116, 201, 202, 203, 206, 207, 230, 231, 232, 234}
HEATING_REGISTERS |= {805, 806, 809, 810}
for _room in range(ROOM_COUNT):
    HEATING_REGISTERS |= {400 + _room, 420 + _room, 440 + _room}
    HEATING_REGISTERS |= {460 + _room, 500 + _room}

GROUND_HEAT_EXCHANGER_REGISTERS = {121, 200, 813}

# What may be written, and the raw values each register accepts.
WRITABLE: dict[int, range] = {
    100: range(0, 5),
    101: range(0, 7),
    103: range(30, 101),
    111: range(0, 2),
    230: range(0, 5),
    231: range(0, 2),
    232: range(0, 2),
    234: range(0, 2),
}
for _room in range(ROOM_COUNT):
    WRITABLE[400 + _room] = range(100, 301)
    WRITABLE[420 + _room] = range(100, 301)
    WRITABLE[440 + _room] = range(0, 2)
    WRITABLE[500 + _room] = range(0, 2)


class ModbusException(Exception):
    """A request the unit answers with an exception code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class MockWgt:
    """The register map of one unit, and the simulation that drives it."""

    registers: dict[int, int] = field(
        default_factory=lambda: dict(INITIAL_REGISTERS)
    )
    has_heating: bool = True
    # The addresses the firmware serves. The simulation may keep a value for
    # any register, but a read or write outside these is refused.
    implemented: set[int] = field(default_factory=set)
    # Room temperatures in °C. Kept apart from the registers so the
    # simulation is not rounded to a tenth on every tick.
    room_temperatures: dict[int, float] = field(default_factory=dict)
    shock_ventilation_left: float = 0.0
    # Seconds run towards the next full hour, per hour counter.
    hour_fractions: dict[int, float] = field(default_factory=dict)
    auxiliary_heating_on: bool = False

    def __post_init__(self) -> None:
        if not self.implemented:
            self.implemented = set(self.registers)
        for room in range(1, ROOM_COUNT + 1):
            self.room_temperatures.setdefault(
                room, self.registers.get(359 + room, 200) / 10
            )

    def read(self, address: int, count: int) -> list[int]:
        """Return ``count`` registers from ``address``, or refuse the block."""
        if not 1 <= count <= MAX_READ_COUNT:
            raise ModbusException(ILLEGAL_DATA_VALUE)
        addresses = range(address, address + count)
        missing = [a for a in addresses if a not in self.implemented]
        if missing:
            _LOGGER.info(
                "Refused read of %s-%s: %s not implemented",
                address,
                address + count - 1,
                missing[0],
            )
            raise ModbusException(ILLEGAL_DATA_ADDRESS)
        _LOGGER.debug("Read %s-%s", address, address + count - 1)
        return [self.registers[a] for a in addresses]

    def write(self, address: int, values: list[int]) -> None:
        """Write ``values`` from ``address``, all of them or none."""
        for offset, value in enumerate(values):
            accepted = WRITABLE.get(address + offset)
            if accepted is None or address + offset not in self.implemented:
                _LOGGER.info("Refused write to read-only %s", address + offset)
                raise ModbusException(ILLEGAL_DATA_ADDRESS)
            if value not in accepted:
                _LOGGER.info(
                    "Refused write of %s to %s: out of range", value, address + offset
                )
                raise ModbusException(ILLEGAL_DATA_VALUE)
        for offset, value in enumerate(values):
            self._write_one(address + offset, value)

    def _write_one(self, address: int, value: int) -> None:
        _LOGGER.info("Write %s = %s", address, value)
        self.registers[address] = value
        if address == 111:
            self.shock_ventilation_left = (
                SHOCK_VENTILATION_MINUTES * 60 if value else 0.0
            )
        # Derived registers follow at once rather than on the next tick, so a
        # read straight after a write already sees the new state.
        self.tick(0)

    def tick(self, seconds: float) -> None:
        """Advance the simulation by ``seconds``."""
        r = self.registers
        self._tick_clock()
        self._tick_shock_ventilation(seconds)
        self._tick_fans()
        if self.has_heating:
            self._tick_heating(seconds)
        else:
            self._tick_rooms_unheated(seconds)
        self._tick_air_path()
        self._tick_operating_hours(seconds)
        for room, temperature in self.room_temperatures.items():
            r[359 + room] = round(temperature * 10)

    def _tick_clock(self) -> None:
        now = datetime.now()
        for address, part in zip(
            range(620, 626),
            (now.year, now.month, now.day, now.hour, now.minute, now.second),
        ):
            self.registers[address] = part

    def _tick_shock_ventilation(self, seconds: float) -> None:
        r = self.registers
        if not r[111]:
            return
        self.shock_ventilation_left = max(0.0, self.shock_ventilation_left - seconds)
        r[112] = math.ceil(self.shock_ventilation_left / 60)
        if not self.shock_ventilation_left:
            _LOGGER.info("Shock ventilation ended")
            r[111] = 0

    def _tick_fans(self) -> None:
        r = self.registers
        mode, speed, shock = r[100], r[101], r[111]
        linear = False
        if mode == 0:
            level = 0
        elif shock:
            level = 4
        elif speed == 5:
            level = max(r[140], r[141])
        elif speed == 6:
            linear = True
            level = min(4, max(1, math.ceil((r[103] - 20) / 20)))
        else:
            level = speed
        r[102] = level
        r[104] = 1 if shock else 0

        flow = r[103] if linear else LEVEL_FLOW[level]
        # Summer exhaust runs the exhaust fan alone.
        supply = 0 if mode == 4 else flow
        r[142], r[143] = supply, flow
        r[144], r[145] = supply * RPM_PER_PERCENT, flow * RPM_PER_PERCENT
        r[117] = 2 if supply else 5
        r[118] = 2 if flow else 5
        r[131] = 1 if flow else 0

    def _outdoor_temperature(self) -> float:
        """A day's swing between 1 and 9 °C, warmest at 15:00."""
        now = datetime.now()
        hour = now.hour + now.minute / 60
        return 5 + 4 * math.sin(2 * math.pi * (hour - 9) / 24)

    def _tick_heating(self, seconds: float) -> None:
        r = self.registers
        function = r[230]
        heating = function in (1, 3, 4) and r[231] == 1
        cooling = function == 2 and r[232] == 1
        hours = seconds / 3600

        demand = cooling_demand = False
        any_auxiliary = False
        for room, temperature in self.room_temperatures.items():
            target = r[399 + room] / 10
            room_demand = heating and temperature < target
            auxiliary = (
                room_demand
                and r[234] == 1
                and r[439 + room] == 1
                and temperature < target - 0.5
            )
            r[459 + room] = 1 if auxiliary else 0
            any_auxiliary |= auxiliary
            demand |= room_demand
            cooling_demand |= cooling and temperature > target

            if room_demand:
                change = HEATING_RATE + (AUXILIARY_HEATING_RATE if auxiliary else 0)
                temperature = min(target, temperature + change * hours)
            elif cooling and temperature > target:
                temperature = max(target, temperature - HEATING_RATE * hours)
            else:
                temperature = self._lose_heat(temperature, hours)
            self.room_temperatures[room] = temperature

        r[114] = 5 if demand else 49 if cooling_demand else 0
        r[116] = 1 if demand else 0
        self.auxiliary_heating_on = any_auxiliary

    def _tick_rooms_unheated(self, seconds: float) -> None:
        for room, temperature in self.room_temperatures.items():
            self.room_temperatures[room] = self._lose_heat(temperature, seconds / 3600)

    def _lose_heat(self, temperature: float, hours: float) -> float:
        """Drift towards a floor of 16 °C, which the house holds without heating."""
        return max(16.0, temperature - LOSS_RATE * hours)

    def _tick_air_path(self) -> None:
        r = self.registers
        outdoor = self._outdoor_temperature()
        rooms = self.room_temperatures.values()
        exhaust = sum(rooms) / len(self.room_temperatures)

        r[209] = round(outdoor * 10)
        r[204] = round(exhaust * 10)
        after_ground = outdoor
        if 200 in self.implemented:
            # The ground sits near 10 °C all year and pulls the air halfway.
            after_ground = (outdoor + 10) / 2
            r[200] = round(after_ground * 10)
            r[121] = 1 if outdoor < 5 else 2 if outdoor > 22 else 0
        r[133] = 1 if after_ground < -3 else 0
        supply = after_ground + 0.8 * (exhaust - after_ground)
        r[205] = round((exhaust + after_ground) / 2 * 10)
        r[208] = round((supply + exhaust) / 2 * 10)

        if self.has_heating:
            running = r[114] == 5
            r[201] = round(after_ground * 10)
            r[202] = round(supply * 10)
            r[203] = round((supply + (8 if running else 0)) * 10)
            r[206] = round((after_ground - 6 if running else after_ground) * 10)
            r[207] = round((42 if running else supply) * 10)

        # The documented opening condition, read on room 1: colder outside than
        # in the room, and the setpoint below the room temperature.
        room = self.room_temperatures[1]
        setpoint = r[400] / 10 if self.has_heating else room
        r[123] = 1 if outdoor < room and setpoint < room else 0

    def _tick_operating_hours(self, seconds: float) -> None:
        r = self.registers
        running = {800: r[143] > 0}
        for level in range(1, 5):
            running[800 + level] = r[102] == level
        if self.has_heating:
            running[805] = r[114] in (5, 49)
            running[806] = r[114] == 49
            running[809] = r[133] != 0
            running[810] = self.auxiliary_heating_on
        if 813 in self.implemented:
            running[813] = r[121] != 0
        for address, on in running.items():
            if not on:
                continue
            total = self.hour_fractions.get(address, 0.0) + seconds
            r[address] += int(total // 3600)
            self.hour_fractions[address] = total % 3600


def _to_word(value: int) -> int:
    """Encode a value as a 16-bit register, negative ones in two's complement."""
    return value & 0xFFFF


def handle_pdu(device: MockWgt, pdu: bytes) -> bytes:
    """Answer one request PDU, as a response or an exception PDU."""
    function = pdu[0]
    try:
        if function == READ_HOLDING_REGISTERS and len(pdu) == 5:
            address, count = struct.unpack(">HH", pdu[1:5])
            values = device.read(address, count)
            payload = b"".join(struct.pack(">H", _to_word(v)) for v in values)
            return bytes([function, len(payload)]) + payload
        if function == WRITE_MULTIPLE_REGISTERS and len(pdu) >= 6:
            address, count, length = struct.unpack(">HHB", pdu[1:6])
            if length != count * 2 or len(pdu) != 6 + length:
                raise ModbusException(ILLEGAL_DATA_VALUE)
            values = list(struct.unpack(f">{count}H", pdu[6:]))
            device.write(address, values)
            return struct.pack(">BHH", function, address, count)
        _LOGGER.info("Refused function code %s", function)
        raise ModbusException(ILLEGAL_FUNCTION)
    except ModbusException as err:
        return bytes([function | 0x80, err.code])


class MockServer:
    """Modbus TCP in front of a :class:`MockWgt`, one session at a time."""

    def __init__(self, device: MockWgt, *, single_session: bool = True) -> None:
        self.device = device
        self.single_session = single_session
        self._active: asyncio.StreamWriter | None = None

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        if self.single_session and self._active is not None:
            # The real unit leaves a second client hanging rather than
            # refusing it, so the client times out instead of failing fast.
            _LOGGER.warning("Ignoring %s: another session is open", peer)
            await self._drain_until_closed(reader, writer)
            return

        self._active = writer
        _LOGGER.info("Session opened by %s", peer)
        try:
            while True:
                header = await reader.readexactly(7)
                transaction, protocol, length, unit = struct.unpack(">HHHB", header)
                pdu = await reader.readexactly(length - 1)
                if protocol != 0 or not pdu:
                    break
                response = handle_pdu(self.device, pdu)
                writer.write(
                    struct.pack(">HHHB", transaction, 0, len(response) + 1, unit)
                    + response
                )
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._active = None
            writer.close()
            _LOGGER.info("Session closed by %s", peer)

    async def _drain_until_closed(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while await reader.read(256):
                pass
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def simulate(self, interval: float = 1.0, speed: float = 1.0) -> None:
        """Tick the simulation forever, ``speed`` times faster than real time."""
        loop = asyncio.get_running_loop()
        last = loop.time()
        while True:
            await asyncio.sleep(interval)
            now = loop.time()
            self.device.tick((now - last) * speed)
            last = now


def _parse_addresses(text: str) -> set[int]:
    """Parse ``208,620-625`` into the addresses it names."""
    addresses: set[int] = set()
    for part in text.split(","):
        start, _, end = part.partition("-")
        addresses.update(range(int(start), int(end or start) + 1))
    return addresses


def _load_diagnostics(path: Path) -> dict[int, int]:
    """Read the register map out of a diagnostics download."""
    data = json.loads(path.read_text())
    registers = data.get("data", data).get("registers", {})
    return {int(a): v for a, v in registers.get("holding", {}).items()}


def build_device(
    *,
    model: str = "wgt",
    ground_heat_exchanger: bool = True,
    refuse: set[int] = frozenset(),
    values: dict[int, int] | None = None,
) -> MockWgt:
    """Build a unit with the hardware and firmware quirks asked for."""
    registers = dict(INITIAL_REGISTERS)
    if values:
        registers.update(values)
    has_heating = model == "wgt"
    dropped = set(refuse)
    if not has_heating:
        dropped |= HEATING_REGISTERS
    if not ground_heat_exchanger:
        dropped |= GROUND_HEAT_EXCHANGER_REGISTERS
    device = MockWgt(
        registers=registers,
        has_heating=has_heating,
        implemented=set(registers) - dropped,
    )
    device.tick(0)
    # A value asked for on the command line wins over the simulation's first
    # tick; the simulation takes over from there on.
    if values:
        device.registers.update(values)
    return device


async def serve(args: argparse.Namespace) -> None:
    values: dict[int, int] = {}
    if args.load:
        values.update(_load_diagnostics(args.load))
    for assignment in args.set:
        address, _, value = assignment.partition("=")
        values[int(address)] = int(value)

    device = build_device(
        model=args.model,
        ground_heat_exchanger=not args.no_ground_heat_exchanger,
        refuse=_parse_addresses(args.refuse) if args.refuse else set(),
        values=values,
    )
    mock = MockServer(device, single_session=not args.multiple_sessions)
    server = await asyncio.start_server(mock.handle, args.bind, args.port)
    _LOGGER.info(
        "Mock %s listening on %s:%s",
        args.model.upper(),
        args.bind or "*",
        args.port,
    )
    async with server:
        await asyncio.gather(server.serve_forever(), mock.simulate(speed=args.speed))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="A mock Schwörer WGT or WRT speaking Modbus TCP."
    )
    parser.add_argument("--bind", default="", help="address to listen on (all)")
    parser.add_argument("--port", type=int, default=502, help="TCP port (502)")
    parser.add_argument(
        "--model", choices=("wgt", "wrt"), default="wgt", help="unit type (wgt)"
    )
    parser.add_argument(
        "--no-ground-heat-exchanger",
        action="store_true",
        help="leave out the ground heat exchanger registers",
    )
    parser.add_argument(
        "--refuse",
        metavar="ADDRESSES",
        help="addresses the firmware does not implement, e.g. 208,620-625",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="ADDRESS=VALUE",
        help="start a register at a raw value, e.g. 240=3; repeatable",
    )
    parser.add_argument(
        "--load",
        type=Path,
        metavar="FILE",
        help="start from the registers in a diagnostics download",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="run the simulation this many times faster than real time (1)",
    )
    parser.add_argument(
        "--multiple-sessions",
        action="store_true",
        help="answer every client rather than only the first",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="log reads too")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
