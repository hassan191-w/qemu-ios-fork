#!/usr/bin/env python3
"""Run the N81 Recovery KBoot image with the vCPU enabled.

This proves that QEMU enters live guest execution and that the ARM PC advances.
It deliberately does not claim that the kernel or Recovery userspace booted.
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


def command(stream, writer, payload):
    writer.write(json.dumps(payload) + "\n")
    writer.flush()
    while True:
        message = read_qmp(stream)
        if "event" not in message:
            if "error" in message:
                raise RuntimeError(f"QMP command failed: {message!r}")
            return message.get("return")


def connect_qmp(path, process):
    deadline = time.monotonic() + 20
    last_error = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"QEMU exited before QMP became available (exit={process.returncode})"
            )
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(path)
            return sock
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            last_error = exc
            sock.close()
            time.sleep(0.05)
    raise RuntimeError(f"Timed out connecting to QMP socket: {last_error}")


def cpu_pc(stream, writer):
    cpus = command(stream, writer, {"execute": "query-cpus"})
    if not isinstance(cpus, list) or not cpus:
        raise RuntimeError(f"QMP returned no CPU state: {cpus!r}")
    pc = cpus[0].get("pc")
    if not isinstance(pc, int):
        raise RuntimeError(f"QMP did not expose an integer ARM PC: {cpus[0]!r}")
    return pc


def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            "usage: test_kboot_runtime.py <qemu-system-arm> <n81-kboot-bundle>"
        )

    binary, bundle = sys.argv[1:]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        raise SystemExit(f"QEMU binary is not executable: {binary}")
    if not os.path.isfile(bundle) or os.path.getsize(bundle) == 0:
        raise SystemExit(f"KBoot bundle is missing or empty: {bundle}")

    with tempfile.TemporaryDirectory(prefix="n81-kboot-runtime-") as temp_dir:
        qmp_path = os.path.join(temp_dir, "qmp.sock")
        serial_path = os.path.join(temp_dir, "serial.log")
        stderr_path = os.path.join(temp_dir, "qemu-stderr.log")
        with open(stderr_path, "w", encoding="utf-8") as stderr_file:
            process = subprocess.Popen(
                [
                    binary,
                    "-M", f"iPod-Touch-4G,kboot={os.path.abspath(bundle)}",
                    "-display", "none",
                    "-serial", f"file:{serial_path}",
                    "-qmp", f"unix:{qmp_path},server=on,wait=off",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_file,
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
                command(stream, writer, {"execute": "qmp_capabilities"})

                time.sleep(2)
                status = command(stream, writer, {"execute": "query-status"})
                if not status or status.get("running") is not True:
                    raise AssertionError(f"Expected live guest execution, got {status!r}")
                pc_before = cpu_pc(stream, writer)
                time.sleep(2)
                if process.poll() is not None:
                    raise AssertionError(
                        f"QEMU exited during runtime probe (exit={process.returncode})"
                    )
                status_after = command(stream, writer, {"execute": "query-status"})
                if not status_after or status_after.get("running") is not True:
                    raise AssertionError(
                        f"Guest stopped during runtime probe: {status_after!r}"
                    )
                pc_after = cpu_pc(stream, writer)
                if pc_after == pc_before:
                    raise AssertionError(
                        f"ARM PC did not advance during live execution: 0x{pc_before:x}"
                    )

                print("PASS: N81 Recovery KBoot launched without -S")
                print("PASS: QMP reports running=true")
                print(f"PASS: ARM PC advanced from 0x{pc_before:x} to 0x{pc_after:x}")
                print("LIMIT: this proves guest instruction execution only; it does not confirm kernel entry or Recovery userspace readiness")
                serial = ""
                if os.path.exists(serial_path):
                    serial = open(serial_path, encoding="utf-8", errors="replace").read()
                print("Serial output bytes:", len(serial.encode("utf-8")))
                command(stream, writer, {"execute": "quit"})
                process.wait(timeout=10)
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

        with open(stderr_path, encoding="utf-8", errors="replace") as f:
            stderr = f.read()
        if stderr.strip():
            print("QEMU stderr (diagnostic):")
            print(stderr[-12000:])


if __name__ == "__main__":
    main()
