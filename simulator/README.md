Simulator for UDP/IP MRF devices
================================

This directory contains scripts that can help with simulating the UDP/IP
interface of MRF timing devices.  They are mainly intended for development use,
allowing some tests do be done without actually needing such a device on the
network.

Please note that the simulation code does not implement any of the devices’
actual behavior. It simply starts with all memory initialized to zero and
accepts write requests, updating the memory at the respective address and
returning the new value for subsequent read requests.

The simulator can be used in two ways: interactively through the `asyncio` REPL
and non-interactively through `simulator.py`.

## Interactive use

In order to use the simulator interactively, start the `asyncio` REPL in this
directory by running `python3 -m asyncio`. In the REPL, execute the following
code in order to start the simulator:

```py
import mrfsim
sim = mrfsim.vme_evr_300_simulator()
await sim.start_server()
```

The server is now available on 127.0.0.1, UDP port 2000. The memory can be
accessed through the network protocol and through the REPL. For example, the
value at the address of the firmware register can be read and written like
this:

```py
sim.read_uint32(0x002c)  # Should return 0.
sim.write_uint32(0x002c, 0x12090207)
```

When the server is not needed any longer, it can be stopped like this:

```py
sim.stop_server()
```

In addition to the `vme_evr_300_simulator` function, there are functions that
create a simulator instance that is appropriate for the other devices
supporting the UDP/IP protocol.

## Non-interactive use

When only the simulated network interface is required, the `mrfsim` module can
be run directly. Run `python3 -m mrfsim --help` for information about the
available command-line options.

## Protocol versions

The simulators for the VME-EVG-230 and VME-EVR-230(RF) only support version 1
of the UDP/IP protocol (16-bit reads and writes, where each write is followed
by a read-back). This is consistent with the protocol versions supported by
this hardware generation.

The simulators for the VME-EVM-300 and VME-EVR-300 support version 1 and
version 2 of the protocol. Protocol version 2 adds 32-bit reads and writes, and
writes without read-back. The protocol version is detected from the size of
each request packet (12 bytes for version 1, 16 bytes for version 2), and the
response uses the same version as the request. Like the actual devices, the
simulator truncates the value of a 16-bit write sent with protocol version 2 to
16 bits.
