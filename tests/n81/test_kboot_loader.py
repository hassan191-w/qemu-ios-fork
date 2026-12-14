#!/usr/bin/env python3
"""Verify that QEMU accepts and stages an N81 KBoot bundle without running it.

This is deliberately a loader smoke test. The CPU is kept paused, so a PASS
does not mean that the kernel or Recovery userspace executed.
"""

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
        if line.strip():
            try:
                return json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Invalid QMP JSON line: {line!r}") from exc


def qmp_command(stream, writer, payload):
    writer.write(json.dumps(payload) + "\n")
    writer.flush()
    while True:
        message = read_qmp(stream)
        if "event" not in message:
            return message


def connect_qmp(path, process):
    deadline = time.monotonic() + 15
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
    if len(sys.argv) != 3:
        raise SystemExit(
            "usage: test_kboot_loader.py <qemu-system-arm> <n81-kboot-bundle>"
        )

    binary, bundle = sys.argv[1:]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        raise SystemExit(f"QEMU binary is not executable: {binary}")
    if not os.path.isfile(bundle) or os.path.getsize(bundle) == 0:
        raise SystemExit(f"KBoot bundle is missing or empty: {bundle}")

    with tempfile.TemporaryDirectory(prefix="n81-kboot-qmp-") as temp_dir:
        qmp_path = os.path.join(temp_dir, "qmp.sock")
        process = subprocess.Popen(
            [
                binary,
                "-M", f"iPod-Touch-4G,kboot={os.path.abspath(bundle)}",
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

            capabilities = qmp_command(stream, writer, {"execute": "qmp_capabilities"})
            if "return" not in capabilities:
                raise RuntimeError(f"QMP negotiation failed: {capabilities!r}")

            source = qmp_command(
                stream, writer,
                {
                    "execute": "qom-get",
                    "arguments": {"path": "/machine", "property": "boot-source"},
                },
            )
            if source.get("return") != "kboot":
                raise AssertionError(f"Expected boot-source=kboot, got {source!r}")

            status = qmp_command(stream, writer, {"execute": "query-status"})
            status_data = status.get("return", {})
            # QEMU reports "prelaunch" for a machine held by -S before the
            # first vCPU start; some builds report "paused". Both are valid
            # only when QMP also confirms running=false.
            if status_data.get("status") not in ("prelaunch", "paused") or status_data.get("running") is not False:
                raise AssertionError(
                    "Expected QEMU to remain stopped under -S "
                    "(prelaunch/paused and running=false), "
                    f"got {status!r}"
                )

            qmp_command(stream, writer, {"execute": "quit"})
            process.wait(timeout=10)
            print(
                "PASS: N81 KBoot bundle accepted; QEMU initialized; CPU remained paused"
            )
            print(
                "LIMIT: this does not execute the kernel or confirm Recovery userspace"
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
            if process.returncode not in (0, None):
                stderr = process.stderr.read() if process.stderr else ""
                if stderr:
                    print(stderr, file=sys.stderr)


if __name__ == "__main__":
    main()
