# voron-trident-250_config

Configuration backup, documentation and measurements for my Voron Trident 250.

## The printer

- **Kinematics:** CoreXY with 0.9° A/B motors, three Z motors with `z_tilt`
- **Host:** NanoPC-T4 running Armbian, Klipper, Moonraker and Fluidd
- **Mainboard:** BTT Octopus (STM32F446)
- **Toolhead:** DragonBurner with an HGX-Lite extruder, TZE3 v3 hotend and a
  Fysetc H36 Combo toolhead board (ADXL345 on board)
- **CAN bus:** mainboard and toolhead board both on `can0`, through a UCAN adapter
- **Homing:** sensorless X/Y; Z homes on the probe

## Contents

| Folder | What's in it |
|---|---|
| [`backup/`](backup/) | Klipper configuration: `printer.cfg`, `moonraker.conf`, Fluidd and KAMP settings, and the `module/` includes (one file per subsystem or hardware variant) |
| [`pi-install/`](pi-install/) | Step-by-step setup of the host: NanoPC-T4, Armbian/Debian, Klipper, G-code automount, migrating between SBCs, MCU firmware |
| [`models/`](models/) | Printed parts I designed or adapted, mostly FreeCAD sources with STLs: DragonBurner toolhead mounts and probe adapters, Z endstop with nozzle wiper, NanoPC-T4 DIN rail mount, filament support arm, case thermometer, UCAN mount |
| [`z-probe_benchmark/`](z-probe_benchmark/) | Thermal drift and repeatability benchmark of inductive Z probes (Panasonic GX-H8A/H12A/H15A, Omron TL-Q5MC, SuperPINDA), with scripts and raw data |
| [`input-shaper/`](input-shaper/) | Resonance measurements by date (`calibration_data_<axis>_<date>.csv/png`) and `Results.txt` with Klipper's recommendations |
| [`vibration-sweep/`](vibration-sweep/) | Toolhead vibration mapped against print direction × speed with the ADXL345, used to pick quiet, VFA-free speeds; includes all sweep data, the derived OrcaSlicer profiles and an A/B test part |

## Key results

- **Input shaper** (latest run, 2026-03-06): X mzv @ 70.6 Hz, Y mzv @ 49.8 Hz.
  Y limits acceleration to about 7300 mm/s².
- **Motor resonance** (vibration sweep, 2026-12): the A/B motors resonate at about
  **54 mm/s motor speed** (540 Hz full-step) and its harmonic at about **108 mm/s**.
  On CoreXY each motor runs at 1× (along X/Y) to 1.41× (diagonals) the print speed,
  so walls hit it at 54/108 mm/s and diagonals at 38/76 mm/s. Details and speed
  recommendations in [`vibration-sweep/README.md`](vibration-sweep/README.md).
