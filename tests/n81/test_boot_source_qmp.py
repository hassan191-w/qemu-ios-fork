#!/usr/bin/env python3
"""Smoke-test the A4 machine's read-only boot-source QMP property."""

import json
import subprocess
import sys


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
    process = subprocess.Popen(
        [
            binary,
            "-M", "iPod-Touch-4G",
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
        if value != "unset":
            raise AssertionError(
                f"Expected an unconfigured machine to report boot-source=unset, got {value!r}"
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
        if unchanged.get("return") != "unset":
            raise AssertionError(
                f"boot-source changed after rejected mutation: {unchanged!r}"
            )

        command(process, {"execute": "quit"})
        process.wait(timeout=10)
        print("PASS: iPod-Touch-4G boot-source is readable and read-only over QMP")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


if __name__ == "__main__":
    main()
