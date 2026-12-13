# N81 Recovery and DFU backend contract

## Scope

This document records the engine boundary required before an Android frontend may advertise
Recovery or DFU for the iPod touch 4G (N81AP / iPod4,1). It deliberately separates
boot selection, guest boot-state evidence, and USB cable attachment.

## Verified starting point

- The N81 machine is an A4 board and its documented normal path is a FirmwareKit KBoot
  bundle (`kboot=`).
- The N81 firmware documentation lists iOS 6.1.6 build 10B500 among the tested KBoot
  firmware builds. That is evidence for the documented normal-KBoot test path, not for
  Recovery or DFU.
- The A4 machine accepts exactly one of `kboot=`, `iboot=`, or `bootrom=`.
- The `bootrom=` path maps the supplied ROM at physical address zero and starts the CPU
  there. The machine code requires a 64 KiB ROM image.
- The machine exposes `usb-cable` / `usb-attached` as cable state. Cable attachment is
  not evidence that the guest entered DFU.
- The current portable iOS UI header exposes board, frame, touch, input, and motion
  interfaces, but no boot-mode request or guest boot-mode readback.

## Implemented first observability step

The A4 machine now exposes a read-only QOM property named `boot-source`:

- `kboot` when the machine is configured with `kboot=`
- `iboot` when configured with `iboot=`
- `secure-rom` when configured with `bootrom=`
- `unset` before a boot input is selected

A QMP client can inspect the configured input with:

```json
{ "execute": "qom-get", "arguments": { "path": "/machine", "property": "boot-source" } }
```

This is intentionally only configuration observability. It does not claim that a kernel,
Recovery userspace, SecureROM, or DFU state has actually been reached. The portable UI
ABI still needs a separate guest-state signal before a frontend can advertise those modes.

## Required engine contract

The frontend must not infer Recovery or DFU from a selected UI tab, an attached cable,
a successful process launch, or the presence of a firmware file.

The engine integration should expose two independent concepts:

1. **Requested boot path** — the startup path selected before machine creation:
   `normal_kboot`, `recovery_kboot`, or `secure_rom`.
2. **Observed guest state** — engine-owned evidence reported by the machine/guest boot
   lifecycle: `starting`, `normal_os`, `recovery_os`, `dfu`, `halted`, or
   `unknown`.

A request is not an observation. Until the engine has positive evidence, the observed
state remains `starting` or `unknown`.

Suggested versioned portable API shape (names are a proposal, not implemented symbols):

- `qemu_ios_portable_boot_request(...)`: validate and set the requested path before
  machine creation; reject unsupported paths rather than silently falling back.
- `qemu_ios_portable_boot_status(...)`: return requested path, observed guest state,
  evidence source, and a monotonically increasing state generation.
- `qemu_ios_portable_usb_set_attached(...)`: update cable state independently.

The ABI must be versioned and size-tagged like the existing portable structs. Status
must be safe to poll from the host thread and must never report a guest state based only
on a host-side request.

## N81 Recovery acceptance gates

1. Build a Recovery KBoot bundle from the N81 10B500 firmware inputs.
2. Start the N81 machine with that bundle through the existing KBoot entry path.
3. Obtain a guest-side signal that the Recovery environment reached its expected
   userspace-ready point; a bundle parse or kernel-entry event alone is insufficient.
4. Report `recovery_os` only after that signal.
5. Reboot with the normal KBoot bundle and confirm the state returns to `normal_os`.
6. Repeat with USB disconnected and connected; Recovery state must not depend on cable
   state.

## N81 DFU acceptance gates

DFU is a separate boot chain and must not be emulated by relabeling Recovery.

1. Identify and validate a legitimate N81 SecureROM/BootROM image and its provenance.
   The current N81 firmware catalog does not provide that ROM.
2. Start through `bootrom=` only when a valid ROM image is available.
3. Demonstrate that the ROM reaches its DFU state using an engine-owned signal.
4. Verify USB device enumeration and DFU transport behavior independently.
5. Report `dfu` only after both the guest-state and transport checks pass.

A 64 KiB image accepted by the machine loader is not, by itself, proof that it is the
correct N81 SecureROM or that DFU works.

## Frontend rule

Until the relevant acceptance gates pass, advertise only the modes actually supported.
USB cable state may be shown separately, but must not turn an unknown guest state into
Recovery or DFU. Keep the existing conservative N81 capability flags unchanged.
