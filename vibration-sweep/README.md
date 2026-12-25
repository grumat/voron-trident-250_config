# Voron vibration sweep

Maps toolhead vibration against **print direction × speed** on a Klipper CoreXY
printer, so you can pick printing speeds that are low in VFAs and low in noise.

For every angle/speed combination the toolhead runs back and forth along that
direction while the ADXL345 on the toolhead board records. Only the
**constant-speed part** of each pass is scored. The acceleration and reversal
shocks are cut out, because VFAs show up during cruise.

Set up for the Trident at `192.168.0.20`: ADXL345 on the H36 Combo over CAN,
0.9° motors (400 full steps), `max_velocity` 300, `max_accel` 3000. The script
reads all of this from Klipper, so nothing needs to be configured.

## One-time setup (Mac)

```bash
cd vibration-sweep   # this folder
python3 -m venv .venv
.venv/bin/pip install numpy
```

Check that the accelerometer files can be copied without a password. Your
`~/.ssh/config` already uses the user `klipper` for this address:

```bash
ssh -o BatchMode=yes 192.168.0.20 'echo ok as $(whoami)'
```

## Before each run

- Let the hotend cool below ~45 °C so the hotend fan stays off. It shakes the toolhead.
- Turn off the part-cooling fan and, if you can, the Nevermore and other fans.
- Home the printer, or add `--home`. Z tilt is not needed: the script only lifts Z
  to 20 mm and then moves in X/Y.

## Run

Preview the plan first. Nothing moves:

```bash
.venv/bin/python voron_vibration_sweep.py run --host 192.168.0.20 --dry-run
```

Real sweep (about 5 minutes; it asks for Enter before moving):

```bash
.venv/bin/python voron_vibration_sweep.py run --host 192.168.0.20
```

Result folder: `sweeps/<date_time>/` with `report.html` (charts plus
recommendations), `results.csv`, the raw accelerometer CSVs and `session.json`.
The velocity and acceleration limits are set back to your config at the end,
even after Ctrl-C.

Useful options:

| Option | Default | Meaning |
|---|---|---|
| `--angles 0,45,90,135` or `0:170:10` | 0,30,45,60,90 | list or range; 135° runs motor B alone, 45° motor A alone |
| `--speeds 20:300:10` or `20:160:6%` | 50 to max_velocity, step 25 | fixed step, or a percentage step (rounded to whole mm/s) for resonances |
| `--accel 5000` | printer max_accel | use the accel you actually print with |
| `--length 150` | 150 mm | longer path = more cruise time at high speed |
| `--cruise-time 2` | 2 s | constant-speed seconds measured per point |
| `--mic` | off | also record sound with the Mac's microphone (needs `pip install sounddevice`) |
| `--driver=stealthchop` | config | A/B driver settings for this run only: `stealthchop`, `stealthchop=<motor mm/s>` (hybrid), `spreadcycle`, `current=<A>`, `interpolate=0\|1`, SpreadCycle chopper `toff=`, `hstrt=`, `hend=`, `tbl=` (raw register values, as `driver_TOFF` etc.), comma separated; restored afterwards |

In zsh, write `--driver=<value>` with `=` when it comes from a shell variable.

Compare finished runs in one report (the first folder is the reference):

```bash
.venv/bin/python voron_vibration_sweep.py compare sweeps/<a> sweeps/<b> --labels "Baseline,StealthChop" --out comparisons/<name>.html
```

Re-analyse a finished run, for example with a different guard time:

```bash
.venv/bin/python voron_vibration_sweep.py analyze sweeps/<folder> --guard 0.08
```

## Reading the report

- **Walls (0°/90°)** and **Surfaces / solid infill (45°/135°)**: speeds ranked by
  the worse of the two angles, matching how OrcaSlicer applies one speed per feature.
- **Best speeds in every direction**: ranked by the *worst* angle; use it for
  features that run in all directions (small perimeters, gap fill, overhangs, curves).
- **Lowest per angle**: useful if you only care about, say, perimeters along X/Y.
- Hover over a point to see the motor A/B speeds and their **full-step frequency**.
  Peaks at the same step frequency across different angles point to motor/driver
  resonance (mid-band resonance) rather than the frame.
- CoreXY: motor A = X+Y, motor B = X−Y. At 0° and 90° both motors run at
  speed v; at 45° motor A runs at 1.41·v and B stands still.

## Results so far (December 2026)

Runs in `sweeps/` (the folder name is the start time):

| Run | Angles | Speeds | Accel | Purpose |
|---|---|---|---|---|
| `20261219_005444` | 0/45/90/135 | 20–300, step 10 | 3000 | first full map |
| `20261219_012432` | 0/45/90/135 | 150–300, step 10 | 5000 | inner walls / infill accel |
| `20261219_013104` | 0/45/90/135 | 20–160, step 6 % | 3000 | fine low-speed map |
| `20261219_110218` | 0–170, step 10 | 22, 32, 46, 72, 86, 190, 210 | 6500 | all directions (organic shapes) |
| `20261219_112105` | 0/45/90/135 | 150–300, step 10 | 3000 | repeat of the first map |
| `20261219_201811` … `221308` | 0/45/90/135 | 20–160, step 6 % | 3000 | driver comparison: baseline, StealthChop, 1.3 A, no interpolation, baseline |
| `20261219_224047`, `230033` | 0/45/90/135 | 20–160, step 6 % | 3000 | baseline and hybrid (StealthChop below 110 mm/s) |
| `20261219_232710`, `20261220_000228` | 0/45/90/135 | 150–300, step 10 | 3000 | baseline and hybrid at profile speeds |
| `20261220_085627` … `111058` | 0/45/90/135 | 20–160, step 6 % | 3000 | chopper: baseline, toff 2, toff 5, hstrt 3, hend 3, tbl 1, baseline |
| `20261223_190040` | 0/45/90/135 | 20–160, step 6 % | 3000 | after a belt adjustment, driver settings unchanged |

Main finding: **one motor resonance at ~54 mm/s motor speed (540 Hz full-step) and
its harmonic at ~108 mm/s.** Walls hit it at 54 and 108 mm/s, diagonals at 38 and
76 mm/s (one motor runs 1.41× faster). Keep each motor out of ~50–58 and
~104–115 mm/s. The 18-angle run confirms this at in-between angles: 46 mm/s peaks
at 10°/80°/100°/170° and 86 mm/s at 20°/70°/110°/160°, exactly where one motor
reaches ~54 or ~108 mm/s. For features that run in all directions, 22, 32 and 72
mm/s are the safe choices below 100.

Repeatability: the repeat at 3000 matches the first run with a median ratio of
0.97 (most points within ±20 %). 5000 mm/s² reads ~11–16 % higher on average,
with the same shape.

Profiles derived from the data are in `orca-profiles/` (copies of the OrcaSlicer
user files; earlier states in `profile-backups/`):

- `0.20mm Claude @Voron`: outer/inner wall 200, top surface 130, solid infill 220,
  small perimeters / small support perimeters / gap fill 72, overhangs 72/32/24/20,
  bridges 22, internal bridges 30, first layer 32, first-layer infill 64.
- `0.20mm Claude Organic @Voron`: the same, but outer and inner walls at 210 (the
  quieter of the two fast speeds measured at all 18 angles).
- Machine profile: resonance avoidance window 46–64 mm/s (was 60–70).

### A/B driver settings

Reports in `comparisons/`. Each variant was set only for its run (`--driver`), with
baselines in the same session, since readings differ more between days (+27 % on
walls) than within one evening (±5–10 %). Starting point: 16 microsteps with
interpolation, SpreadCycle, 1.4 A.

| Variant | Vibration vs SpreadCycle | Verdict |
|---|---|---|
| 1.3 A instead of 1.4 A | ±0 % (peaks 10–20 % lower, within the scatter) | no real difference |
| No interpolation | +7 % (session drift was +5 %) | no real difference; keep interpolation |
| StealthChop | −12 % median, but see below | not usable at print speeds |
| Hybrid, StealthChop below 110 mm/s | −18 % at 20–160 mm/s, **+39 %** at 150–300 mm/s | not worth it |
| Chopper toff 2 / toff 5 / hstrt 3 / hend 3 / tbl 1 | +5 / +5 / +8 / +9 / +8 % (session drift +7 %) | no real difference; keep Klipper defaults |

StealthChop removes the motor resonance: at 54 mm/s it drops by about 75 %, at
108 mm/s by 35–65 %. But by motor speed it adds a bump at 115–130 mm/s and gets
5–10× worse above about 150 mm/s. The hybrid keeps the low-speed gain and loses the
bump, but at wall and infill speeds it still vibrates more than plain SpreadCycle
(0° about 2.5×, up to 6600 mm/s² at 210–220 mm/s), even though the drivers should
be in SpreadCycle there. Walls and infill are most of the print time and where wall
VFAs come from, so **the drivers stay on SpreadCycle** and the profiles keep the
speeds out of the resonances (`comparisons/20261219_drivers.html`,
`20261219_hybrid.html`, `20261220_hybrid_fast.html`).

The SpreadCycle chopper (Klipper defaults TOFF 3, HSTRT 5, HEND 0, TBL 2) was varied
one field at a time on 2026-12-20. Every variant, and the closing baseline, read
5–9 % above the opening one, and no variant lowered the resonance peaks at 54/108 mm/s
(walls) or 38/76 mm/s (diagonals) below the opening baseline, so the defaults stay
(`comparisons/20261220_chopper.html`).

### After the belt adjustment (2026-12-23)

Same settings as the two 2026-12-20 baselines. The motor resonance peaks are still at
54/108 mm/s (walls) and 38/76 mm/s (diagonals). Median vibration was 3 % above the
opening baseline, while the closing one was 7 % above it, so there is no measurable
change and the profile speeds stay (`comparisons/20261223_belts.html`).

Klipper's resonance test (`TEST_RESONANCES`) on each belt path, run right after the
sweep, shows matched belts: the same peaks at 45.5 and 62.8 Hz and 97 % correlation.
Belt A (`AXIS=1,1`) is about 14 % stronger at the lower peak, belt B (`AXIS=1,-1`)
about 20 % at the upper one. There is no belt test from before the adjustment. The
data is in `../input-shaper/` (`belt_a_…`, `belt_b_…`).

A crack in the upper left XY joint was noticed afterwards, so these measurements were
probably taken with a cracked part. It was replaced on 2026-12-24 and the belts were
tensioned. The repeated resonance tests give X 70.0 Hz, Y 48.8 Hz, and both belts peak
at 48.5 and 68.8 Hz with 98.7 % correlation. The `20261224_105700` files are the
reference for matched belts; the belts settled afterwards (see the top README). The
vibration sweep itself hasn't been repeated with the new part yet.

## Things to try once you have a baseline

Re-run the sweep after each change and compare the reports:

- the August driver setup: 32 microsteps without interpolation (needs a
  `stepper.cfg` edit and a Klipper restart; can't be set with `--driver`)
- `klipper_tmc_autotune`
- belt tension: compare the 45° and 135° results (each loads one belt path), and run
  `TEST_RESONANCES` with `AXIS=1,1` and `AXIS=1,-1` against the 2026-12-24 belt files
- after a few prints with the new XY joint: repeat 20–160 and 150–300 mm/s at
  0/45/90/135° to confirm the profile speeds

## Notes

- Motion uses `SET_VELOCITY_LIMIT … MINIMUM_CRUISE_RATIO=0` during the sweep so
  each pass is a clean trapezoid that can be timed exactly from Klipper's print
  clock. Your config values are restored afterwards.
- If segments show `partial_data` or `no_accel_samples`, the accelerometer
  stream dropped samples. On CAN, a bus bitrate of 1000000 is recommended for
  accelerometer streaming.
- Accelerometer files are written by Klipper to `/tmp` on the Pi as
  `adxl345-nswXXXXXX_*.csv` and copied with `scp` at the end. If the copy fails,
  the script prints the exact `scp` and `analyze` commands to run by hand.
