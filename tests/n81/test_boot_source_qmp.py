#!/usr/bin/env python3
"""Smoke-test the A4 machine's read-only boot-source QMP property."""

import json
import os
import subprocess
import sys
import tempfile


def read_qmp(process):
    line = process.stdout.readline()
    if not line:
        stderr = process.stderr.read()
        raise RuntimeError(f"QEMU closed the QMP stream unexpectedly: {stderr}")
    return json.loads(line)


def command(process, payload):
    process.stdin.write(json.dumps(payload) + "\n")
    process.stdin.flush()
    while True:
        message = read_qmp(process)
        if "event" not in message:
            return message


def main():
    binary = sys.argv[1] if len(sys.argv) > 1 else "build/qemu-system-arm"
    # The machine validates the SecureROM image size during initialization.
    # A zero-filled 64 KiB placeholder is sufficient here because this test
    # never releases the CPU or executes firmware instructions.
    rom_fd, rom_path = tempfile.mkstemp(prefix="n81-test-rom-")
    with os.fdopen(rom_fd, "wb") as rom_file:
        rom_file.write(bytes(65536))

    process = subprocess.Popen(
        [
            binary,
            "-M", f"iPod-Touch-4G,bootrom={rom_path}",
            "-nodefaults",
            "-display", "none",
            "-S",
            "-qmp", "stdio",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        greeting = read_qmp(process)
        if "QMP" not in greeting:
            raise RuntimeError(f"Missing QMP greeting: {greeting!r}")

        capabilities = command(process, {"execute": "qmp_capabilities"})
        if "return" not in capabilities:
            raise RuntimeError(f"QMP capability negotiation failed: {capabilities!r}")

        response = command(
            process,
            {
                "execute": "qom-get",
                "arguments": {"path": "/machine", "property": "boot-source"},
            },
        )
        value = response.get("return")
        if value != "secure-rom":
            raise AssertionError(
                f"Expected bootrom=/dev/null to report boot-source=secure-rom, got {value!r}"
            )

        # The property describes machine configuration; QMP clients must not
        # be able to turn it into a guest Recovery/DFU status flag.
        mutation = command(
            process,
            {
                "execute": "qom-set",
                "arguments": {
                    "path": "/machine",
                    "property": "boot-source",
                    "value": "recovery",
                },
            },
        )
        if "error" not in mutation:
            raise AssertionError(
                f"Expected boot-source to be read-only, got {mutation!r}"
            )

        unchanged = command(
            process,
            {
                "execute": "qom-get",
                "arguments": {"path": "/machine", "property": "boot-source"},
            },
        )
        if unchanged.get("return") != "secure-rom":
            raise AssertionError(
                f"boot-source changed after rejected mutation: {unchanged!r}"
            )

        # Cable state is an independent runtime input. Toggling it must not
        # promote an unknown guest into Recovery or DFU.
        cable = command(
            process,
            {
                "execute": "qom-set",
                "arguments": {
                    "path": "/machine",
                    "property": "usb-cable",
                    "value": False,
                },
            },
        )
        if "return" not in cable:
            raise AssertionError(f"Could not detach the emulated USB cable: {cable!r}")

        detached = command(
            process,
            {
                "execute": "qom-get",
                "arguments": {"path": "/machine", "property": "usb-cable"},
            },
        )
        if detached.get("return") is not False:
            raise AssertionError(f"Expected usb-cable=false, got {detached!r}")

        after_detach = command(
            process,
            {
                "execute": "qom-get",
                "arguments": {"path": "/machine", "property": "boot-source"},
            },
        )
        if after_detach.get("return") != "secure-rom":
            raise AssertionError(
                f"USB detach incorrectly changed boot-source: {after_detach!r}"
            )

        command(process, {"execute": "quit"})
        process.wait(timeout=10)
        print("PASS: boot-source is read-only and independent of USB cable state")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.unlink(rom_path)


if __name__ == "__main__":
    main()
