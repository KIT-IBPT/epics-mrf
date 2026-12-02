"""
Simulate an MRF UDP/IP device.
"""

import argparse
import asyncio
import collections.abc
import dataclasses
import enum
import logging
import struct
import typing

# Address offset used by the VME-EVG-230.
ADDRESS_OFFSET_VME_EVG_230 = 0x80000000

# Address offset used by the VME-EVM-300.
ADDRESS_OFFSET_VME_EVM_300 = 0x80000000

# Address offset used by the VME-EVR-230.
ADDRESS_OFFSET_VME_EVR_230 = 0x7A000000

# Address offset used by the VME-EVR-300.
ADDRESS_OFFSET_VME_EVR_300 = 0x80000000

# Memory size for an EVG.
MEMORY_SIZE_EVG = 0x10000

# Memory size for an EVM.
MEMORY_SIZE_EVM = 0x40000

# Memory size for an EVR.
MEMORY_SIZE_EVR = 0x38000

# Structure representing a UDP packet of the MRF protocol (version 1).
_mrf_packet_v1_struct = struct.Struct("!BbHII")

# Structure representing a UDP packet of the MRF protocol (version 2).
_mrf_packet_v2_struct = struct.Struct("!BbHIII")

# Logger for this module.
logger = logging.getLogger(__name__)


class _AccessType(enum.IntEnum):
    """
    Type of memory access requested by a packet.

    The access types that are marked as only valid with protocol version 2
    are rejected when they are used in a packet that uses protocol version 1.
    """

    READ16 = 1
    """
    Read a 16-bit word.
    """

    WRITE16 = 2
    """
    Write a 16-bit word and read it back.
    """

    WRITE16_NO_READBACK = 3
    """
    Write a 16-bit word without reading it back (only valid with protocol
    version 2).
    """

    READ32 = 4
    """
    Read a 32-bit word (only valid with protocol version 2).
    """

    WRITE32 = 5
    """
    Write a 32-bit word and read it back (only valid with protocol version 2).
    """

    WRITE32_NO_READBACK = 6
    """
    Write a 32-bit word without reading it back (only valid with protocol
    version 2).
    """


class _ProtocolVersion(enum.Enum):
    """
    Version of the MRF UDP/IP protocol used by a packet.
    """

    V1 = 1
    """
    Protocol version 1 (12-byte packets with a 16-bit data field), supporting
    16-bit reads and writes, where each write is followed by a read-back.
    """

    V2 = 2
    """
    Protocol version 2 (16-byte packets with a 32-bit data field), supporting
    16-bit and 32-bit reads and writes, with or without read-back.
    """


class _Status(enum.IntEnum):
    """
    Status code of a response packet.
    """

    OK = 0
    """
    The request was processed successfully.
    """

    INVALID_ADDRESS = -1
    """
    The requested address is invalid.
    """

    FPGA_TIMEOUT = -2
    """
    The FPGA did not respond in time (never reported by the simulator because
    it does not simulate the FPGA).
    """

    INVALID_COMMAND = -3
    """
    The requested access type is invalid.
    """


@dataclasses.dataclass
class _MrfPacket:
    """
    Packet of the MRF UDP/IP protocol.

    The ``protocol_version`` defines the on-wire format. In protocol version 1,
    the ``data`` field is 16 bits wide, in protocol version 2 it is 32 bits
    wide.
    """

    access_type: int
    address: int
    data: int
    protocol_version: _ProtocolVersion
    ref: int
    status: int

    @staticmethod
    def decode(
        packet_data: typing.Union[bytearray, bytes],
        protocol_v2_supported: bool,
    ) -> "_MrfPacket":
        """
        Decode a packet.

        The protocol version is inferred from the size of the packet.

        Args:
            packet_data: on-wire representation of the packet.
            protocol_v2_supported: whether packets using protocol version 2
                are accepted. If ``False``, only packets using protocol
                version 1 are accepted.

        Returns:
            decoded packet.

        Raises:
            ValueError: if the size of the packet does not match the size of
                any of the supported protocol versions.
        """
        packet_size = len(packet_data)
        if packet_size == _mrf_packet_v1_struct.size:
            access_type, status, data, address, ref = (
                _mrf_packet_v1_struct.unpack(packet_data)
            )
            return _MrfPacket(
                access_type, address, data, _ProtocolVersion.V1, ref, status
            )
        if protocol_v2_supported and packet_size == _mrf_packet_v2_struct.size:
            access_type, status, _, address, ref, data = (
                _mrf_packet_v2_struct.unpack(packet_data)
            )
            return _MrfPacket(
                access_type, address, data, _ProtocolVersion.V2, ref, status
            )
        if protocol_v2_supported:
            expected_sizes = (
                f"{_mrf_packet_v1_struct.size} or "
                f"{_mrf_packet_v2_struct.size}"
            )
        else:
            expected_sizes = f"{_mrf_packet_v1_struct.size}"
        raise ValueError(
            f"Packet size is {packet_size} bytes, not the expected "
            f"{expected_sizes} bytes."
        )

    def encode(self) -> bytes:
        """
        Encode the packet.

        Returns:
            on-wire representation of the packet, using the format of the
            packet's protocol version.
        """
        if self.protocol_version is _ProtocolVersion.V1:
            return _mrf_packet_v1_struct.pack(
                self.access_type,
                self.status,
                self.data,
                self.address,
                self.ref,
            )
        return _mrf_packet_v2_struct.pack(
            self.access_type,
            self.status,
            0,
            self.address,
            self.ref,
            self.data,
        )


class _MrfProtocol(asyncio.DatagramProtocol):

    def __init__(
        self,
        address_offset: int,
        protocol_v2_supported: bool,
        simulator: "DeviceSimulator",
    ):
        self._address_offset = address_offset
        self._protocol_v2_supported = protocol_v2_supported
        self._simulator = simulator
        self._transport: asyncio.DatagramTransport | None = None

    def connection_lost(self, exc: Exception | None) -> None:
        self._simulator._stopped()  # pylint: disable=protected-access

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        # In Python 3.12 and older, the transport passed here does not
        # implement asyncio.DatagramTransport, so we cannot use an assertion
        # here. However, it implements the sendto(…) function, which is all we
        # need, so we can act like it implemented asyncio.DatagramTransport.
        self._transport = transport  # type: ignore

    def datagram_received(
        self, data: bytes, addr: tuple[str | typing.Any, int]
    ) -> None:
        try:
            packet = _MrfPacket.decode(data, self._protocol_v2_supported)
        except ValueError as err:
            logger.error(
                "Error in packet received from %s:%d: %s",
                addr[0],
                addr[1],
                err,
            )
            return
        # Apply the address offset.
        address = packet.address - self._address_offset
        # Process the packet depending on the access type.
        try:
            if packet.protocol_version is _ProtocolVersion.V1:
                self._process_v1(packet, address)
            else:
                self._process_v2(packet, address)
        except IndexError:
            packet.status = _Status.INVALID_ADDRESS
        # Send the response.
        assert self._transport is not None
        self._transport.sendto(packet.encode(), addr)

    def _process_v1(self, packet: _MrfPacket, address: int) -> None:
        sim = self._simulator
        if packet.access_type == _AccessType.READ16:
            packet.data = sim.read_uint16(address)
        elif packet.access_type == _AccessType.WRITE16:
            sim.write_uint16(address, packet.data)
            packet.data = sim.read_uint16(address)
        else:
            packet.status = _Status.INVALID_COMMAND
            return
        packet.status = _Status.OK

    def _process_v2(self, packet: _MrfPacket, address: int) -> None:
        sim = self._simulator
        if packet.access_type == _AccessType.READ16:
            packet.data = sim.read_uint16(address)
        elif packet.access_type == _AccessType.READ32:
            packet.data = sim.read_uint32(address)
        elif packet.access_type in (
            _AccessType.WRITE16,
            _AccessType.WRITE16_NO_READBACK,
        ):
            # Like the firmware of the actual devices, we silently truncate
            # values that do not fit into 16 bits.
            sim.write_uint16(address, packet.data & 0xFFFF)
            if packet.access_type == _AccessType.WRITE16:
                packet.data = sim.read_uint16(address)
        elif packet.access_type in (
            _AccessType.WRITE32,
            _AccessType.WRITE32_NO_READBACK,
        ):
            sim.write_uint32(address, packet.data)
            if packet.access_type == _AccessType.WRITE32:
                packet.data = sim.read_uint32(address)
        else:
            packet.status = _Status.INVALID_COMMAND
            return
        packet.status = _Status.OK


class DeviceSimulator:
    """
    Provides a UDP/IP server simulating an MRF timing device.

    Args:
        memory_size: size of the simulated memory (in bytes). Requests to
            access memory addresses that reference memory beyond
            the specified size fail.
        network_address_offset: offset at which the address space of the
            simulated device is exposed over the network. This offset is
            substracted from the addresses that are specified when accessing
            the simulated device over the network.
        protocol_v2_supported: whether the simulated device supports protocol
            version 2 (in addition to protocol version 1). If ``False``, only
            protocol version 1 is supported.
    """

    def __init__(
        self,
        *,
        memory_size: int,
        network_address_offset: int,
        protocol_v2_supported: bool = False,
    ):
        self._memory = bytearray(memory_size)
        self._network_address_offset = network_address_offset
        self._protocol_v2_supported = protocol_v2_supported
        self._server_stopped_event: asyncio.Event | None = None
        self._transport: asyncio.DatagramTransport | None = None

    def _stopped(self) -> None:
        if self._server_stopped_event is None:
            return
        self._server_stopped_event.set()
        self._server_stopped_event = None

    def _validate_address(self, address, length):
        if address < 0:
            raise IndexError("Address is negative.")
        if address + length > len(self._memory):
            raise IndexError("Address is too large.")

    def read_uint16(self, address: int) -> int:
        """
        Read a 16 bit unsigned integer.

        Args:
            address: address of the 16-bit word that shall be read.

        Returns:
            value that is stored at the specified address.

        Raises:
            IndexError: if address is less than zero or if the specified word
                extends beyond the memory limit.
        """
        self._validate_address(address, 2)
        return int.from_bytes(
            self._memory[address : address + 2], byteorder="big"
        )

    def read_uint32(self, address: int) -> int:
        """
        Read a 32 bit unsigned integer.

        Args:
            address: address of the 32-bit word that shall be read.

        Returns:
            value that is stored at the specified address.

        Raises:
            IndexError: if address is less than zero or if the specified word
                extends beyond the memory limit.
        """
        self._validate_address(address, 4)
        return int.from_bytes(
            self._memory[address : address + 4], byteorder="big"
        )

    async def start_server(
        self,
        *,
        bind_address: str = "127.0.0.1",
        bind_port: int = 2000,
    ) -> None:
        """
        Start a UDP/IP server for the simulated device.

        Args:
            bind_address: host address to which the socket is bound.
            bind_port: UDP port to which the socket is bound.

        Raises:
            RuntimeError: if the server has already been started and not
                stopped since or if there is no running event loop.
        """
        if self._server_stopped_event is not None:
            raise RuntimeError("The server has already been started.")

        event_loop = asyncio.get_running_loop()

        def create_protocol():
            return _MrfProtocol(
                self._network_address_offset,
                self._protocol_v2_supported,
                self,
            )

        try:
            self._server_stopped_event = asyncio.Event()
            self._transport, _ = await event_loop.create_datagram_endpoint(
                create_protocol,
                (bind_address, bind_port),
                reuse_port=True,
            )
        except:
            self._stopped()
            raise

    async def stop_server(self) -> None:
        """
        Stop the server.

        If the server is not running, this is a no-op.
        """
        if self._transport is None:
            return
        self._transport.close()
        self._transport = None

    async def wait_for_server_stopped(self) -> None:
        """
        Wait until the server has stopped.
        """
        if self._server_stopped_event is None:
            return
        await self._server_stopped_event.wait()

    def write_uint16(self, address: int, value: int) -> None:
        """
        Write a 16 bit unsigned integer.

        Args:
            address: address of the 16-bit word that shall be written.
            value: value that shall be written.

        Raises:
            IndexError: if address is less than zero or if the specified word
                extends beyond the memory limit.
            OverflowError: if the specified ``value`` exceeds the range of an
                unsigned 16-bit integer.
        """
        self._validate_address(address, 2)
        self._memory[address : address + 2] = value.to_bytes(
            2, byteorder="big"
        )

    def write_uint32(self, address: int, value: int) -> None:
        """
        Write a 32 bit unsigned integer.

        Args:
            address: address of the 32-bit word that shall be written.
            value: value that shall be written.

        Raises:
            IndexError: if address is less than zero or if the specified word
                extends beyond the memory limit.
            OverflowError: if the specified ``value`` exceeds the range of an
                unsigned 32-bit integer.
        """
        self._validate_address(address, 4)
        self._memory[address : address + 4] = value.to_bytes(
            4, byteorder="big"
        )


async def main(args: collections.abc.Sequence[str] | None = None) -> None:
    """
    Process command-line arguments and run the server.

    This function never returns normally. Instead, it can only be stopped by
    cancelling the task, which typically happens due to a keyboard interrupt.

    Args:
      args: command-line arguments. If ``None``, ``sys.argv`` is used.
    """
    device_type_to_function = {
        "vme-evg-230": vme_evg_230_simulator,
        "vme-evm-300": vme_evm_300_simulator,
        "vme-evr-230": vme_evr_230_simulator,
        "vme-evr-300": vme_evr_300_simulator,
    }

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--bind-address",
        default="127.0.0.1",
        help="Address to which the server binds",
    )
    parser.add_argument(
        "--bind-port",
        default=2000,
        type=int,
        help="UDP port to which the server binds",
    )
    parser.add_argument("device_type", choices=device_type_to_function.keys())
    parsed_args = parser.parse_args(args)
    simulator = device_type_to_function[parsed_args.device_type]()
    await simulator.start_server(
        bind_address=parsed_args.bind_address, bind_port=parsed_args.bind_port
    )
    await simulator.wait_for_server_stopped()


def vme_evg_230_simulator() -> DeviceSimulator:
    """
    Return a simulator for the VME-EVG-230.

    Returns:
        instance that simulates a VME-EVG-230.
    """
    return DeviceSimulator(
        memory_size=MEMORY_SIZE_EVG,
        network_address_offset=ADDRESS_OFFSET_VME_EVG_230,
    )


def vme_evm_300_simulator() -> DeviceSimulator:
    """
    Return a simulator for the VME-EVM-300.

    Returns:
        instance that simulates a VME-EVM-300.
    """
    return DeviceSimulator(
        memory_size=MEMORY_SIZE_EVM,
        network_address_offset=ADDRESS_OFFSET_VME_EVM_300,
        protocol_v2_supported=True,
    )


def vme_evr_230_simulator() -> DeviceSimulator:
    """
    Return a simulator for the VME-EVR-230 or VME-EVR-230RF.

    Returns:
        instance that simulates a VME-EVR-230 or VME-EVR-230RF.
    """
    return DeviceSimulator(
        memory_size=MEMORY_SIZE_EVR,
        network_address_offset=ADDRESS_OFFSET_VME_EVR_230,
    )


def vme_evr_300_simulator() -> DeviceSimulator:
    """
    Return a simulator for the VME-EVR-300.

    Returns:
        instance that simulates a VME-EVR-300.
    """
    return DeviceSimulator(
        memory_size=MEMORY_SIZE_EVR,
        network_address_offset=ADDRESS_OFFSET_VME_EVR_300,
        protocol_v2_supported=True,
    )
