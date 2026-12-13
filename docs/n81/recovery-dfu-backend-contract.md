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


## Concrete guest-state evidence protocol (design, not yet implemented)

The next Recovery signal must be guest-originated. A host-side command such as
`qom-set`, selecting a Recovery bundle, or entering a UI mode must never set the
observed state.

A suitable implementation can extend the existing guest-call boundary, but must use
a new, versioned call number rather than overloading `QC_GLES_PING`:

1. When the VM is created, the engine creates a fresh session generation and a
   random challenge. The challenge is not a firmware secret; it prevents stale
   reports from a previous VM session being mistaken for current evidence.
2. A small Recovery-only guest component reports a fixed state code and the
   challenge after Recovery userspace has completed its own readiness checks.
   The component must not be included in the normal OS image.
3. The A4 machine validates the call number, protocol version, challenge, board
   identity (N81), and allowed transition. Unknown codes and stale challenges are
   rejected.
4. The engine records the observation with its evidence source and session
   generation. A host thread reads a copied, size-tagged snapshot through atomics
   or a lock-protected API; it must not walk QOM or machine state directly.
5. Reset, VM teardown, or a new boot generation clears the observation before the
   next guest can report. A normal-OS report is accepted only from a separate
   normal-OS guest component.
6. The Android frontend displays the observed state only. It cannot submit a
   guest-state report on the guest's behalf.

The first implementation should support only `starting`, `recovery_os`, and
`normal_os`. DFU remains out of scope for this protocol: it requires a real N81
SecureROM execution path and independent USB DFU enumeration/transport evidence.

### Required tests for the protocol

- Reject an incorrect challenge, unsupported protocol version, unknown state code,
  and report from a non-N81 board.
- Reject a report from a previous session after reset and after VM restart.
- Verify that a host-side boot-path selection cannot change observed state.
- Verify that cable attach/detach does not change observed state.
- Verify that only the Recovery guest component can publish `recovery_os`.
- Poll the portable status API from a non-QEMU host thread while the VM resets;
  the result must be race-free and return `unknown`/ `starting` during transition.

This section is an implementation contract only. Until the guest component, engine
storage, portable readback, and tests exist, the machine must not report Recovery as
confirmed.


## Existing guest-call ABI constraints (verified in source)

The A4 machine already has a guest-call trap at CP15 `QEMU_CALL`. Its handler in
`hw/arm/ipad1.c` reads a `qemu_call_t`, dispatches the call number, and writes the
response. The shared wire definitions live in
`include/hw/arm/guest-services/general.h`.

The current wire layout is frozen:

- `qemu_call_t` is exactly 52 bytes: 4-byte call number, 32-byte argument union,
  8-byte return value, and 8-byte error field.
- The header contains a build-time assertion for this size because existing guest
  agents compiled into NAND images use the same offsets.
- Any new boot-state request must therefore use an argument structure no larger
  than 32 bytes. Widening the union would silently move the response fields and
  break already-shipped agents.
- `QC_GLES_PING` (0x141) is only a trap/liveness probe. Its successful response
  proves that a guest instruction reached the host handler; it does not prove
  Recovery, normal OS, or DFU state.
- The currently defined guest-call IDs extend through `QC_PKG_REPORT` (0x172).
  A future boot-state call needs an explicitly allocated, versioned ID and a
  matching guest-side implementation; no such ID or implementation is added by
  this documentation change.

The handler in `ipad1.c` already obtains the BQL for calls that need machine
state. Any boot-state observation must be recorded on that QEMU-thread path and
published to the host through a separate copied/status API. The Android thread
must not inspect machine/QOM state directly.

This source inspection narrows the implementation path but does not establish
that a Recovery guest agent exists or that N81 Recovery has booted. The portable
frontend capability flags remain unchanged until the guest reporter, engine
state lifecycle, readback API, and end-to-end tests are implemented.


## Existing package loader is not a Recovery reporter

Source inspection found `contrib/it-boot/it_boot.c`, which uses the existing
`QC_PKG_OFFER` / `QC_PKG_READ` / `QC_PKG_REPORT` calls to stage and launch
packages from the normal installed system. Its documented launch path is a
`launchd` job on the system volume. That makes it useful infrastructure for
normal-OS guest components, but it is not evidence that the N81 Recovery
ramdisk has started or reached userspace readiness.

No N81 Recovery-specific guest reporter was identified in the inspected paths.
The Recovery implementation must therefore include or build a small reporter
into the Recovery environment itself (or establish an equivalent guest-originated
signal from that environment). Reusing a normal-system `it_boot` report would
conflate two different boot environments and must not be accepted as
`recovery_os` evidence.


## Trust boundary: a guest report is an observation, not cryptographic proof

The CP15 guest-call interface is callable by guest code; the host does not currently
authenticate the identity of the calling process or prove that a particular
Recovery ramdisk supplied the call. A per-session challenge prevents stale reports
from an earlier VM generation, but it does not by itself prevent a normal guest
kernel or userspace process from requesting the challenge and submitting a
`recovery_os` value.

Therefore the proposed guest reporter protocol is suitable for lifecycle
instrumentation and debugging only until the source of the report is bound to a
trusted boot fact. Before the frontend labels Recovery as verified, the engine
needs an independently checked basis for that binding (for example, a measured
and authenticated Recovery boot artifact/chain with a board-appropriate trust
anchor). A guest-provided state string, a successful QEMU_CALL, USB cable state,
or a selected `kboot=` / `iboot=` path is not sufficient on its own.

Tests must include a normal-OS guest attempting to submit the Recovery state and
confirm that the host refuses to promote it to verified Recovery. If the current
emulated boot chain cannot establish that trust boundary, the UI must label the
result as an unverified guest claim rather than confirmed Recovery.

## Recovery KBoot artifact and QEMU loader compatibility (2026-12-13)

A separate FirmwareKit CI run for `n81ap-10B500` successfully decrypted the official
RestoreRamDisk, checked the Recovery filesystem, and built a Recovery KBoot bundle.
Its non-firmware report recorded:

- bundle size: 23,763,008 bytes;
- SHA-256: `8a463ef74b31d2af2bd8743a1af6ce83bae492799fc090d10e7866a9db6a25d7`;
- load address: `0x40000000`;
- entry address: `0x40086084`;
- boot-arguments address: `0x41642000`;
- boot arguments end in `rd=md0`;
- Recovery userspace checks found all required files, including `sbin/launchd`,
  `private/etc/rc.boot`, and `usr/local/bin/restored_external`.

The workflow explicitly deleted the generated firmware bundle after validation and
reported `runtime_boot_confirmed: false`. The report is evidence of a structurally
built artifact and populated Recovery filesystem only; it is not evidence that the
kernel or Recovery userspace ran.

Source inspection of `ipad1_cpu_reset()` shows that the existing `kboot=` path
accepts the generic `K48KBOOT` trailer, stages the kernel image at its declared
physical load address, loads each declared `K48SEG` segment, sets r0 to the
boot-arguments address, and starts at the declared entry address. It does not
currently branch on a Recovery-specific mode. The reported N81 addresses are
inside the board's 256 MiB DRAM window, so there is no obvious address-range
conflict with the existing loader. This is a compatibility indication, not a
runtime result.

### Next runtime gate

The next test must preserve the generated Recovery KBoot bundle long enough to
launch the compiled `qemu-system-arm` with
`-M iPod-Touch-4G,kboot=<bundle>`, capture guest serial output, and observe
Recovery-specific userspace readiness. The test must fail closed if it sees only
QEMU process startup, a KBoot trailer, kernel entry, or a generic guest-call ping.
A successful result must identify the Recovery environment itself. Until that
test passes, Recovery remains unconfirmed and the frontend capability flags stay
unchanged.
