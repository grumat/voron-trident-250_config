# voron-trident-250_config

Configuration backup, documentation and measurements for my Voron Trident 250,
built from a CopyMaster3D Trident 250 kit.

## The printer

- **Kinematics:** CoreXY with 0.9° A/B motors, three Z motors with `z_tilt`
- **Host:** NanoPC-T4 running Armbian, Klipper, Moonraker and Fluidd
- **Mainboard:** BTT Octopus (STM32F446)
- **Toolhead:** DragonBurner with an HGX-Lite extruder, TZE3 v3 hotend and a
  Fysetc H36 Combo toolhead board (ADXL345 on board). The TZE3 uses one-piece
  nozzles with the heat break built in, so a nozzle swaps quickly as a single part.
- **CAN bus:** mainboard and toolhead board both on `can0`, with the
  Octopus itself as the USB-to-CAN bridge (Klipper firmware, no separate adapter)
- **Homing:** sensorless X/Y (replaced Hall-effect endstops); Z homes on the probe

## Contents

| Folder | What's in it |
|---|---|
| [`backup/`](backup/) | Klipper configuration: `printer.cfg`, `moonraker.conf`, Fluidd and KAMP settings, and the `module/` includes (one file per subsystem or hardware variant) |
| [`pi-install/`](pi-install/) | Step-by-step setup of the host: NanoPC-T4, Armbian/Debian, Klipper, G-code automount, migrating between SBCs, MCU firmware |
| [`models/`](models/) | Printed parts I designed or adapted, mostly FreeCAD sources with STLs: DragonBurner toolhead mounts and probe adapters, Z endstop with nozzle wiper, NanoPC-T4 DIN rail mount, filament support arm, case thermometer, UCAN mount |
| [`z-probe_benchmark/`](z-probe_benchmark/) | Thermal drift and repeatability benchmark of inductive Z probes (Panasonic GX-H8A/H12A/H15A, Omron TL-Q5MC, SuperPINDA), with scripts and raw data |
| [`input-shaper/`](input-shaper/) | Resonance measurements by date (`calibration_data_<axis>_<date>.csv/png`, `belt_<a\|b>_<date>.csv`) and `Results.txt` with Klipper's recommendations |
| [`vibration-sweep/`](vibration-sweep/) | Toolhead vibration mapped against print direction × speed with the ADXL345, used to pick quiet, VFA-free speeds; includes all sweep data, the derived OrcaSlicer profiles and an A/B test part |

## Build history

Reconstructed from my research folders and this repo's history. Dates before
November 2025 are when material was collected, which is roughly when a part was
being considered, not necessarily when it was installed.

| When | Stage |
|---|---|
| 2024 | Planning: Stealthburner, Mellow Fly-UTOR umbilical board, Mellow SB2040 v3, Stealthburner mount for the TZ-E3 v2 hotend |
| Jul–Aug 2025 | Build from the CopyMaster3D Trident 250 kit; OrcaSlicer, KAMP and the LCD menu set up |
| Aug–Oct 2025 | Toolhead experiments: BTT EBB36, Afterburner, Voron SB PCB, Mellow SHT36 v3, MiniSB extruder mounts; Mini Stealth evaluated but never built; umbilical connections over USB, CAN and RS232 |
| Nov 2025 | First input shaper measurement |
| Jan 2026 | DragonBurner toolhead with a TZE3 mount; NanoPC-T4 host |
| Feb 2026 | FYSETC UCAN adapter and H36 Combo toolhead board on CAN; inductive Z probe benchmark |
| Mar 2026 | Mechanical review; latest input shaper run |
| Sep–Oct 2026 | Tried 1.8° A/B steppers and reverted to the 0.9° motors: louder, with no visible VFA improvement; input shaper recalibrated |
| Dec 2026 | Vibration sweep and speed profiles derived from it; cracked upper left XY joint replaced, belts tensioned, input shaper recalibrated |

The `backup/module/` folder still holds configs from earlier stages: extruder
control for the Octopus, SHT36 and H36; Volcano, Rapido, TZ v4 and TZE3 v3 hotends;
Stealthburner LEDs; Z switch and Z probe endstops; sensor and sensorless homing.
X/Y first homed on Hall-effect endstops (`homing-sensor.cfg`), later replaced by
sensorless homing. The chamber also got a Voron Daylight light bar (`caselight.cfg`).

The Stealthburner was the only toolhead that deformed in use. It looks great but
its thermal design is poor: "bonito e ordinário", as we say in Portuguese. The
DragonBurner replaced it and won over the Mini Stealth by its simplicity. The
toolhead is printed in Spectrum PET-G Matt, chosen for its colours. It doesn't
reach the 100 °C of Spectrum's PETG HT, but its datasheet (Vicat 85 °C, HDT 80/70 °C)
beats other brands. Its weak point is layer adhesion, even at the hotend's maximum
temperature, after baking the parts on the bed for 1.5 h, and with a coat of
superglue. The DragonBurner's fan ducts have thin walls, which hold up in most
filaments but not in this one.

The Rapido was the worst part I tested: an expensive hotend that went into a
drawer for good. Its config is kept only as a record. The TZ v4 worked well,
but its Bambu-style screw mounting doesn't hold in a PETG-printed toolhead; it
would likely need stiffer ABS parts, which I can't print at home since I only
use non-toxic filaments.

Of the umbilical links I tried, the H36 Combo's RS232 serial link was the worst:
its noise rejection was poor, the toolhead board mostly failed to be detected at
boot, and when it was, the connection dropped mid-print. USB, the "modern"
option, was rejected too: any interference makes the device re-enumerate, the USB
handshake interrupts the link, and Klipper's real-time communication stops the
print at once. CAN replaced both, first through a UCAN
adapter and now with the Octopus as the USB-to-CAN bridge.

CAN works well, with one weak spot that every umbilical link shares: Z homing
and probing. The inductive probe is read by the toolhead board while the Octopus
drives the Z steppers, so every probe trigger has to be synchronized between two
controllers over the link. Any link can add enough time skew to exceed Klipper's
limits, so this occasionally fails; with CAN the error rate is acceptable but not
zero. The ideal umbilical would add two or three wires so the probe connects
directly to the Octopus, keeping the trigger and the steppers on one controller.

Z first homed on a switch (`endstop_z_switch.cfg`). Once the printer was heat
soaked it proved less precise than a Panasonic inductive sensor, which replaced it
(see [`z-probe_benchmark/`](z-probe_benchmark/)). The switch is still wired to DIAG2.

## Key results

- **Input shaper** (in use since 2026-12-24): X mzv @ 70.0 Hz, Y mzv @ 48.8 Hz, measured
  after replacing the upper left XY joint and tensioning the belts. Y limits
  acceleration to about 7000 mm/s² (`max_accel` is 6500). Before that, X 63.6 Hz and
  Y 45.6 Hz were in use (from 2026-10-01; that raw data isn't in `input-shaper/`).
- **Belts** (reference since 2026-12-25): **105 Hz** left and right, plucked with the
  printer cold (bed off for hours, chamber around 27 °C) and the toolhead at X125 Y145,
  which leaves a free length of roughly 150 mm. Measured with the "Frequency Measure"
  tool of the Smart Belt Drive app. A warm printer reads higher. Below about 100 Hz:
  retension and repeat the resonance tests.
  - 2026-12-24, after tensioning: 116.5/115 Hz, belt curves correlate at 98.7 %.
  - 2026-12-25, after about 9.5 h of printing and a night's cooling: left 105 Hz, right
    too slack to ring; a quarter turn on its tensioner brought it back to 105 Hz. Both
    still read 105 Hz after the resonance tests. Correlation 94.7 %, X 65.6 Hz,
    Y 48.6 Hz; the input shaper stays. Still to confirm after the next long print.
- **Upper left XY joint**: cracked from the old filament's weak layer adhesion,
  noticed after the 2026-12-23 tests and replaced on 2026-12-24. In the first test with
  the new part, before retensioning the belts and checking the screws, X and Y measured
  only 56.2 and 39.8 Hz, so recheck the tension after any gantry work.
- **Fans** (2026-12-25, to reduce noise): the two GDSTIME 6020 controller fans run at 35 %
  (45 % before; 65 % in the summer), and the exhaust target is 42 °C (35 °C before, which
  meant about 80–100 % while printing). A printed tunnel lets a 4010 fan blow directly on
  the stepper drivers and solved their overheating alarms from the summer; the sensor
  glued to a heatsink base reads around 50 °C. Above 60 °C: raise the controller fans.
- **A/B steppers** (since 2026-09-28): 16 microsteps with interpolation, SpreadCycle
  (`stealthchop_threshold = 0`), 1.4 A. The vibration sweep was measured with these.
- **Motor resonance** (vibration sweep, 2026-12): the A/B motors resonate at about
  **54 mm/s motor speed** (540 Hz full-step) and its harmonic at about **108 mm/s**.
  On CoreXY each motor runs at 1× (along X/Y) to 1.41× (diagonals) the print speed,
  so walls hit it at 54/108 mm/s and diagonals at 38/76 mm/s. Details and speed
  recommendations in [`vibration-sweep/README.md`](vibration-sweep/README.md).
- **Driver settings** (2026-12-19/20): StealthChop removes most of that resonance at
  low speed but vibrates far more at wall and infill speeds; a hybrid (StealthChop
  below 110 mm/s) still adds 39 % at 150–300 mm/s. 1.3 A and disabling interpolation
  make no real difference, nor do the SpreadCycle chopper settings (TOFF, HSTRT, HEND,
  TBL varied one at a time). The drivers stay on SpreadCycle with Klipper's defaults.
