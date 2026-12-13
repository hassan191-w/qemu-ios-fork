#!/usr/bin/env python3
"""Smoke-test the A4 machine's read-only boot-source QMP property."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time


def read_qmp(stream):
    while True:
        line = stream.readline()
        if not line:
            raise RuntimeError("QEMU closed the QMP stream unexpectedly")
        # Be tolerant of harmless blank lines around the JSON stream.
        if line.strip():
            try:
                return json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Invalid QMP JSON line: {line!r}") from exc


def command(stream, writer, payload):
    writer.write(json.dumps(payload) + "\n")
    writer.flush()
    while True:
        message = read_qmp(stream)
        if "event" not in message:
            return message


def connect_qmp(path, process):
    deadline = time.monotonic() + 10
    last_error = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"QEMU exited before opening QMP (exit={process.returncode})"
            )
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.connect(path)
            return connection
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            last_error = exc
            connection.close()
            time.sleep(0.05)
    raise RuntimeError(f"Timed out connecting to QMP socket: {last_error}")


def main():
    binary = sys.argv[1] if len(sys.argv) > 1 else "build/qemu-system-arm"
    # The machine validates the SecureROM image size during initialization.
    # A zero-filled placeholder is sufficient because this test never releases
    # the CPU or executes firmware instructions.
    rom_fd, rom_path = tempfile.mkstemp(prefix="n81-test-rom-")
    with os.fdopen(rom_fd, "wb") as rom_file:
        rom_file.write(bytes(65536))

    with tempfile.TemporaryDirectory(prefix="n81-qmp-") as temp_dir:
        qmp_path = os.path.join(temp_dir, "qmp.sock")
        process = subprocess.Popen(
            [
                binary,
                "-M", f"iPod-Touch-4G,bootrom={rom_path}",
                "-display", "none",
                "-S",
                "-qmp", f"unix:{qmp_path},server=on,wait=off",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        connection = None
        stream = None
        writer = None
        try:
            connection = connect_qmp(qmp_path, process)
            connection.settimeout(10)
            stream = connection.makefile("r", encoding="utf-8", newline="\n")
            writer = connection.makefile("w", encoding="utf-8", newline="\n")
            greeting = read_qmp(stream)
            if "QMP" not in greeting:
                raise RuntimeError(f"Missing QMP greeting: {greeting!r}")

            capabilities = command(stream, writer, {"execute": "qmp_capabilities"})
            if "return" not in capabilities:
                raise RuntimeError(
                    f"QMP capability negotiation failed: {capabilities!r}"
                )

            response = command(
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "boot-source"},
                },
            )
            if response.get("return") != "secure-rom":
                raise AssertionError(
                    "Expected bootrom placeholder to report boot-source=secure-rom, "
                    f"got {response!r}"
                )

            mutation = command(
                stream, writer,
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
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "boot-source"},
                },
            )
            if unchanged.get("return") != "secure-rom":
                raise AssertionError(
                    f"boot-source changed after rejected mutation: {unchanged!r}"
                )

            attached = command(
                stream, writer,
                {
                    "execute": "qom-set",
                    "arguments": {
                        "path": "/machine",
                        "property": "usb-cable",
                        "value": True,
                    },
                },
            )
            if "return" not in attached:
                raise AssertionError(f"Could not attach USB cable: {attached!r}")

            attached_state = command(
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "usb-cable"},
                },
            )
            if attached_state.get("return") is not True:
                raise AssertionError(
                    f"Expected usb-cable=true, got {attached_state!r}"
                )

            after_attach = command(
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "boot-source"},
                },
            )
            if after_attach.get("return") != "secure-rom":
                raise AssertionError(
                    "USB attach incorrectly changed boot-source: "
                    f"{after_attach!r}"
                )

            cable = command(
                stream, writer,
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
                raise AssertionError(f"Could not detach USB cable: {cable!r}")

            detached = command(
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "usb-cable"},
                },
            )
            if detached.get("return") is not False:
                raise AssertionError(f"Expected usb-cable=false, got {detached!r}")

            after_detach = command(
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "boot-source"},
                },
            )
            if after_detach.get("return") != "secure-rom":
                raise AssertionError(
                    "USB detach incorrectly changed boot-source: "
                    f"{after_detach!r}"
                )

            command(stream, writer, {"execute": "quit"})
            process.wait(timeout=10)
            print(
                "PASS: boot-source is read-only and independent of USB attach/detach state"
            )
        finally:
            if stream is not None:
                stream.close()
            if writer is not None:
                writer.close()
            if connection is not None:
                connection.close()
            if process.poll() is None:
                process.kill()
                process.wait()
    os.unlink(rom_path)


if __name__ == "__main__":
    main()
