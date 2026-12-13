# N81 automated checks

## QMP boot-source smoke test

Run after building `qemu-system-arm`:

```sh
python3 tests/n81/test_boot_source_qmp.py build/qemu-system-arm
```

The test creates a temporary 65,536-byte zero-filled SecureROM placeholder and starts the N81 machine paused with `bootrom=<temporary-file>`. The placeholder satisfies the machine's image-size validation only; the CPU remains paused and no firmware instructions execute.
It checks only that:

- the configured boot entry is reported as `secure-rom`;
- the QMP property is read-only;
- attaching and detaching the emulated USB cable does not change the configured boot entry.

This is a machine-property and QMP regression test. It does **not** execute SecureROM,
boot iBoot, load iOS, enter Recovery, enumerate Apple's DFU USB protocol, or prove
that a guest is in any particular boot mode.

## Recovery / DFU evidence required

Do not advertise Recovery or DFU support based on `boot-source`, USB cable state,
or an untrusted guest self-report. Recovery needs a reproducible N81 Recovery
ramdisk boot with guest-side evidence tied to the active boot session. DFU needs
a separate SecureROM-backed test and observable USB DFU transport behavior.

The firmware images and device-specific assets are not stored in this repository;
tests that require them must fetch and verify the exact IPSW/build and record
checksums without committing proprietary firmware.
