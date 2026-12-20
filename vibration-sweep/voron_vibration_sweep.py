#!/usr/bin/env python3
"""
voron_vibration_sweep.py - map toolhead vibration (and optionally sound) against
print direction and speed on a Klipper CoreXY printer (Voron 2.4 / Trident).

For every angle x speed combination the toolhead runs back and forth along that
direction, while the toolhead accelerometer (ADXL345 / LIS2DW / ... on the CAN
toolhead board) records. Only the constant-speed (cruise) part of each pass is
scored, so the acceleration and reversal shocks are left out. That is the part
where VFAs are printed.

Subcommands
  run      drive the printer through Moonraker, collect data, write the report
  analyze  re-run the analysis on a finished sweep folder (e.g. other --guard)
  compare  put several finished sweeps side by side (e.g. driver settings)
  devices  list audio input devices (only for the optional --mic measurement)

Only numpy is required. sounddevice is needed for --mic only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import html
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave

try:
    import numpy as np
except ImportError:  # pragma: no cover
    sys.exit("numpy is required:  python3 -m pip install numpy")

ACCEL_TYPES = ("adxl345", "lis2dw", "lis3dh", "mpu9250", "mpu6050", "icm20948", "bmi160")
EDGE_MARGIN = 5.0  # mm kept clear of the axis limits


# --------------------------------------------------------------------------- helpers
def parse_list(s: str) -> list[float]:
    return [float(x) for x in s.split(",") if x.strip()]


def parse_range(s: str) -> list[float]:
    """'50:350:25' -> 50,75,...,350 ; '20:160:6%' -> geometric steps of 6 %, rounded
    to whole mm/s (at least 1 mm/s apart) ; '100,150,200' -> list."""
    if ":" in s and s.strip().endswith("%"):
        a, b, c = s.split(":")
        a, b, r = float(a), float(b), 1 + float(c.rstrip("%")) / 100
        out, v = [], a
        while round(v) <= b:
            if not out or round(v) > out[-1]:
                out.append(float(round(v)))
            v = max(v * r, out[-1] + 1)
        if out[-1] < b:
            out.append(float(b))
        return out
    if ":" in s:
        a, b, c = (float(x) for x in s.split(":"))
        n = int(math.floor((b - a) / c + 1e-9))
        return [round(a + i * c, 3) for i in range(n + 1)]
    return parse_list(s)


def fmt(v: float) -> str:
    return f"{v:g}"


# --------------------------------------------------------------------------- Moonraker
class Moonraker:
    def __init__(self, host: str, api_key: str | None = None):
        if not host.startswith("http"):
            host = "http://" + host
        if ":" not in host.split("//", 1)[1]:
            host += ":7125"
        self.base = host.rstrip("/")
        self.api_key = api_key

    def _req(self, method, path, body=None, timeout=60):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("X-Api-Key", self.api_key)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())["result"]
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            try:
                msg = json.loads(msg)["error"]["message"]
            except Exception:
                pass
            raise RuntimeError(f"Klipper/Moonraker error: {msg}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Cannot reach Moonraker at {self.base}: {e.reason}") from None

    def query(self, *objs: str) -> dict:
        return self._req("GET", "/printer/objects/query?" + "&".join(objs))["status"]

    def gcode(self, script: str, timeout=600):
        return self._req("POST", "/printer/gcode/script", {"script": script}, timeout)


def printer_info(mr: Moonraker) -> dict:
    st = mr.query("toolhead", "print_stats", "extruder=temperature", "configfile=settings")
    th = st["toolhead"]
    settings = st["configfile"]["settings"]
    sx = settings.get("stepper_x", {})
    rt = settings.get("resonance_tester", {})
    chip_section = rt.get("accel_chip") or rt.get("accel_chip_x")
    if not chip_section:
        found = [k for k in settings if k.split()[0] in ACCEL_TYPES]
        chip_section = found[0] if found else None
    return {
        "kinematics": settings.get("printer", {}).get("kinematics", "?"),
        "axis_min": th["axis_minimum"][:3],
        "axis_max": th["axis_maximum"][:3],
        "position": th["position"][:3],
        "homed_axes": th.get("homed_axes", ""),
        "max_velocity": th["max_velocity"],
        "max_accel": th["max_accel"],
        "minimum_cruise_ratio": th.get("minimum_cruise_ratio"),
        "max_accel_to_decel": th.get("max_accel_to_decel"),
        "state": st.get("print_stats", {}).get("state", "?"),
        "extruder_temp": st.get("extruder", {}).get("temperature", 0.0),
        "rotation_distance": float(sx.get("rotation_distance", 40)),
        "full_steps": int(sx.get("full_steps_per_rotation", 200)),
        "accel_chip_section": chip_section,
        "accel_chip": chip_section.split()[-1] if chip_section else None,
        "drivers": driver_config(settings),
    }


def restore_limits_gcode(info: dict) -> str:
    g = f"SET_VELOCITY_LIMIT VELOCITY={info['max_velocity']} ACCEL={info['max_accel']}"
    if info.get("minimum_cruise_ratio") is not None:
        g += f" MINIMUM_CRUISE_RATIO={info['minimum_cruise_ratio']}"
    elif info.get("max_accel_to_decel") is not None:
        g += f" ACCEL_TO_DECEL={info['max_accel_to_decel']}"
    return g


def test_limits_gcode(info: dict, velocity: float, accel: float) -> str:
    # Cruise ratio 0 so every pass is a clean trapezoid we can time exactly.
    g = f"SET_VELOCITY_LIMIT VELOCITY={velocity:.0f} ACCEL={accel:.0f}"
    if info.get("minimum_cruise_ratio") is not None:
        g += " MINIMUM_CRUISE_RATIO=0"
    elif info.get("max_accel_to_decel") is not None:
        g += f" ACCEL_TO_DECEL={accel:.0f}"
    return g


# --------------------------------------------------------------------------- A/B stepper drivers
AB_STEPPERS = ("stepper_x", "stepper_y")
# SpreadCycle chopper fields, raw register values as in Klipper's driver_<FIELD> options:
# toff 1..15 (0 would switch the driver off), hstrt 0..7 (= 1..8), hend 0..15 (= -3..12), tbl 0..3
CHOPPER_FIELDS = {"toff": (1, 15), "hstrt": (0, 7), "hend": (0, 15), "tbl": (0, 3)}
CHOPPER_DEFAULTS = {"toff": 3, "hstrt": 5, "hend": 0, "tbl": 2}  # Klipper's defaults for TMC2208/2209


def driver_config(settings: dict) -> dict:
    """Configured TMC settings of the A/B steppers, as Klipper parsed them."""
    out = {}
    for st in AB_STEPPERS:
        sec = next((k for k in settings if k.startswith("tmc") and k.split()[-1] == st), None)
        tmc = settings.get(sec, {}) if sec else {}
        out[st] = {"driver": sec.split()[0] if sec else None,
                   "microsteps": settings.get(st, {}).get("microsteps"),
                   "run_current": tmc.get("run_current"),
                   "interpolate": tmc.get("interpolate"),
                   "stealthchop_threshold": tmc.get("stealthchop_threshold"),
                   **{f: tmc.get(f"driver_{f}", CHOPPER_DEFAULTS[f]) for f in CHOPPER_FIELDS}}
    return out


def parse_driver_spec(spec: str | None) -> dict:
    """--driver stealthchop,current=1.3,interpolate=0  ->  {"mode": ..., "current": ..., "interpolate": ...}"""
    out = {}
    for tok in (spec or "").replace(" ", "").split(","):
        if not tok:
            continue
        k, _, v = tok.partition("=")
        k = k.lower()
        if k in ("stealthchop", "spreadcycle") and not v:
            out["mode"] = k
        elif k == "stealthchop" and v:
            out["mode"] = "hybrid"
            out["threshold"] = float(v)
            if out["threshold"] <= 0:
                sys.exit("--driver stealthchop=<v>: v must be a motor speed above 0 mm/s")
        elif k == "current" and v:
            out["current"] = float(v)
        elif k in ("interpolate", "intpol") and v in ("0", "1"):
            out["interpolate"] = int(v)
        elif k in CHOPPER_FIELDS and v.isdigit():
            lo, hi = CHOPPER_FIELDS[k]
            if not lo <= int(v) <= hi:
                sys.exit(f"--driver: {k} must be {lo}..{hi} (raw register value)")
            out[k] = int(v)
        else:
            sys.exit(f"--driver: cannot read '{tok}'. Use stealthchop, stealthchop=<mm/s>, spreadcycle, "
                     "current=<A>, interpolate=0|1, toff=, hstrt=, hend=, tbl=")
    return out


def driver_gcode(cfg: dict, want: dict) -> tuple[str, str]:
    """G-code that applies `want` to the A/B drivers, and G-code that puts back the configured values.
    Nothing is written to the config files: a Klipper restart also restores everything."""
    apply, restore = [], []
    for st in AB_STEPPERS:
        c = cfg[st]
        hs = want.get("hstrt", c.get("hstrt", 5))
        he = want.get("hend", c.get("hend", 0))
        if hs + he > 18:  # datasheet: HSTRT + HEND <= 16 in real values (hstrt+1, hend-3)
            sys.exit(f"--driver: hstrt {hs} + hend {he} is too high (raw sum must be at most 18)")
        for f in CHOPPER_FIELDS:
            if f in want:
                apply.append(f"SET_TMC_FIELD STEPPER={st} FIELD={f} VALUE={want[f]}")
                restore.append(f"SET_TMC_FIELD STEPPER={st} FIELD={f} VALUE={c.get(f, CHOPPER_DEFAULTS[f])}")
        if "current" in want:
            apply.append(f"SET_TMC_CURRENT STEPPER={st} CURRENT={want['current']:g}")
            restore.append(f"SET_TMC_CURRENT STEPPER={st} CURRENT={c['run_current']:g}")
        if "interpolate" in want:
            apply.append(f"SET_TMC_FIELD STEPPER={st} FIELD=intpol VALUE={want['interpolate']}")
            restore.append(f"SET_TMC_FIELD STEPPER={st} FIELD=intpol VALUE={int(bool(c['interpolate']))}")
        if "mode" in want:
            # Klipper: StealthChop is on below the tpwmthrs speed (en_spreadcycle=0); 0xfffff = never.
            thr = c["stealthchop_threshold"]
            if want["mode"] in ("stealthchop", "hybrid"):
                # VELOCITY is the stepper's own speed, i.e. motor A/B speed, not print speed
                v = want.get("threshold", 999999)
                apply += [f"SET_TMC_FIELD STEPPER={st} FIELD=en_spreadcycle VALUE=0",
                          f"SET_TMC_FIELD STEPPER={st} FIELD=tpwmthrs VELOCITY={v:g}"]
            else:
                apply.append(f"SET_TMC_FIELD STEPPER={st} FIELD=tpwmthrs VALUE=1048575")
            if thr is None:
                restore += [f"SET_TMC_FIELD STEPPER={st} FIELD=tpwmthrs VALUE=1048575",
                            f"SET_TMC_FIELD STEPPER={st} FIELD=en_spreadcycle VALUE=1"]
            elif float(thr) > 0:
                restore.append(f"SET_TMC_FIELD STEPPER={st} FIELD=tpwmthrs VELOCITY={float(thr):g}")
            else:
                restore.append(f"SET_TMC_FIELD STEPPER={st} FIELD=tpwmthrs VALUE=1048575")
    return "\n".join(apply), "\n".join(restore)


def driver_label(cfg: dict, want: dict) -> str:
    c = cfg["stepper_x"]
    thr = c.get("stealthchop_threshold")
    mode = (f"stealthchop<{want['threshold']:g}" if want.get("mode") == "hybrid" else want.get("mode")) or ("spreadcycle" if thr is None or float(thr) <= 0 else
                                "stealthchop" if float(thr) >= 9999 else f"stealthchop<{float(thr):g}")
    ip = want.get("interpolate", None)
    ip = bool(c.get("interpolate")) if ip is None else bool(ip)
    cur = want.get("current", c.get("run_current"))
    chop = ""
    if any(f in want for f in CHOPPER_FIELDS):
        chop = ", " + " ".join(f"{f} {want.get(f, c.get(f, CHOPPER_DEFAULTS[f]))}" for f in CHOPPER_FIELDS)
    return f"{c.get('microsteps')} µsteps{' +interp' if ip else ''}, {mode}, {cur:g} A{chop}"


# --------------------------------------------------------------------------- planning
def motor_speeds(v: float, angle_deg: float) -> tuple[float, float]:
    """CoreXY: motor A (stepper_x) = X+Y, motor B (stepper_y) = X-Y."""
    th = math.radians(angle_deg)
    vx, vy = v * math.cos(th), v * math.sin(th)
    return vx + vy, vx - vy


def plan_segments(angles, speeds, length, accel, cruise_time, center, rd, fs) -> list[dict]:
    segs = []
    for a in angles:
        th = math.radians(a)
        ux, uy = math.cos(th), math.sin(th)
        p1 = (center[0] - ux * length / 2, center[1] - uy * length / 2)
        p2 = (center[0] + ux * length / 2, center[1] + uy * length / 2)
        for v in speeds:
            va, vb = motor_speeds(v, a)
            t_acc = v / accel
            cruise_len = length - v * v / accel
            seg = {
                "angle": a, "speed": v,
                "motor_a": round(va, 2), "motor_b": round(vb, 2),
                "step_hz_a": round(abs(va) / rd * fs, 1),
                "step_hz_b": round(abs(vb) / rd * fs, 1),
                "p1": [round(p1[0], 3), round(p1[1], 3)],
                "p2": [round(p2[0], 3), round(p2[1], 3)],
                "t_acc": t_acc, "flags": [],
            }
            if cruise_len / v < 0.12:
                seg.update(valid=False, n=0, t_cruise=max(cruise_len, 0) / v, T=0.0)
                seg["flags"].append("no_cruise")
            else:
                t_cruise = cruise_len / v
                n = max(2, math.ceil(cruise_time / t_cruise))
                seg.update(valid=True, n=n, t_cruise=t_cruise, T=2 * t_acc + t_cruise)
            seg["name"] = f"a{int(round(a))}_v{int(round(v))}"
            segs.append(seg)
    return segs


def seg_moves(seg: dict) -> str:
    f = seg["speed"] * 60
    out = []
    for i in range(seg["n"]):
        x, y = seg["p2"] if i % 2 == 0 else seg["p1"]
        out.append(f"G1 X{x:.3f} Y{y:.3f} F{f:.0f}")
    return "\n".join(out)


def cruise_windows(seg: dict, t_end: float, guard: float) -> list[tuple[float, float]]:
    """Cruise intervals of every pass, counted back from the motion end time."""
    wins = []
    n, T = seg["n"], seg["T"]
    for k in range(n):
        start = t_end - (n - k) * T
        a = start + seg["t_acc"] + guard
        b = start + seg["t_acc"] + seg["t_cruise"] - guard
        if b - a >= 0.05:
            wins.append((a, b))
    return wins


# --------------------------------------------------------------------------- microphone
class Recorder:
    def __init__(self, device, samplerate, channel):
        import sounddevice as sd  # noqa: local import, optional dependency

        info = sd.query_devices(device, "input")
        self.sr = int(samplerate or info["default_samplerate"])
        self.channel = channel
        self.blocks: list[np.ndarray] = []
        self.t0: float | None = None
        self.overflows = 0
        self.stream = sd.InputStream(device=device, samplerate=self.sr, channels=channel,
                                     dtype="float32", blocksize=1024, callback=self._cb)

    def _cb(self, indata, frames, time_info, status):
        if status.input_overflow:
            self.overflows += 1
        if self.t0 is None:
            lag = 0.0
            if time_info.currentTime and time_info.inputBufferAdcTime:
                lag = max(0.0, time_info.currentTime - time_info.inputBufferAdcTime)
            self.t0 = time.monotonic() - lag
        self.blocks.append(indata[:, self.channel - 1].copy())

    def start(self):
        self.stream.start()
        for _ in range(200):
            if self.t0 is not None:
                return
            time.sleep(0.01)
        raise RuntimeError("Microphone delivered no audio (check device and macOS microphone permission).")

    def stop(self) -> np.ndarray:
        self.stream.stop()
        self.stream.close()
        return np.concatenate(self.blocks) if self.blocks else np.zeros(0, np.float32)


def write_wav(path, x: np.ndarray, sr: int):
    pcm = (np.clip(x, -1, 1) * 2147483647).astype("<i4")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(4)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def read_wav(path) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as w:
        sr, sw, nch = w.getframerate(), w.getsampwidth(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    dtype = {2: "<i2", 4: "<i4"}[sw]
    x = np.frombuffer(raw, dtype=dtype).astype(np.float64) / (2 ** (8 * sw - 1))
    return x[::nch], sr


# --------------------------------------------------------------------------- run
def cmd_devices(_args):
    import sounddevice as sd
    print(sd.query_devices())


def cmd_run(args):
    angles = parse_range(args.angles)
    use_accel = not args.no_accel

    if args.host:
        mr = Moonraker(args.host, args.api_key)
        info = printer_info(mr)
    elif args.dry_run:
        mr = None
        info = {"kinematics": "corexy", "axis_min": [0, 0, 0], "axis_max": [300, 300, 250],
                "position": [150, 150, 30], "homed_axes": "xyz", "max_velocity": 300,
                "max_accel": 10000, "minimum_cruise_ratio": 0.5, "max_accel_to_decel": None,
                "state": "standby", "extruder_temp": 25, "rotation_distance": 40,
                "full_steps": 200, "accel_chip_section": "adxl345", "accel_chip": "adxl345",
                "drivers": {st: {"driver": "tmc2209", "microsteps": 16, "run_current": 1.0, "interpolate": True,
                                 "stealthchop_threshold": 0} for st in AB_STEPPERS}}
        print("(dry run without --host: assuming a 300x300 CoreXY)")
    else:
        sys.exit("--host is required (Moonraker address, e.g. voron.local)")

    if args.speeds:
        speeds = parse_range(args.speeds)
    else:  # default: 50 mm/s up to the printer's configured max_velocity
        speeds = parse_range(f"50:{math.floor(info['max_velocity'] / 25) * 25}:25")
    if max(speeds) > info["max_velocity"]:
        print(f"NOTE: testing above your configured max_velocity ({info['max_velocity']:g} mm/s); "
              "it is raised only during the sweep and restored afterwards.")
    accel = args.accel or float(info["max_accel"])
    chip = args.chip or info["accel_chip"]
    if use_accel and not chip:
        sys.exit("No accelerometer found in the printer config. Give --chip, or use --no-accel with --mic.")
    if not use_accel and not args.mic:
        sys.exit("Nothing to measure: --no-accel needs --mic.")
    lo, hi = info["axis_min"], info["axis_max"]
    center = parse_list(args.center) if args.center else [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]
    segs = plan_segments(angles, speeds, args.length, accel, args.cruise_time, center,
                         info["rotation_distance"], info["full_steps"])

    want = parse_driver_spec(args.driver)
    drv_apply, drv_restore = driver_gcode(info["drivers"], want) if want else ("", "")
    drv_label = driver_label(info["drivers"], want)
    if want.get("mode") == "stealthchop" and max(speeds) > 200:
        print("WARNING: StealthChop loses torque at high speed; consider --speeds up to about 160.")

    # ---- safety checks
    problems = []
    if info["kinematics"] != "corexy":
        print(f"WARNING: kinematics is '{info['kinematics']}', motor A/B speeds assume CoreXY.")
    for s in segs:
        for (x, y) in (s["p1"], s["p2"]):
            if not (lo[0] + EDGE_MARGIN <= x <= hi[0] - EDGE_MARGIN and lo[1] + EDGE_MARGIN <= y <= hi[1] - EDGE_MARGIN):
                problems.append(f"{s['angle']}°: point ({x:.1f},{y:.1f}) is outside the safe area")
                break
    if problems:
        sys.exit("Path does not fit, use a smaller --length or another --center:\n  " + "\n  ".join(sorted(set(problems))))
    skipped = [s for s in segs if not s["valid"]]
    if skipped:
        print(f"NOTE: {len(skipped)} speed(s) never reach a cruise phase with length {args.length} mm and "
              f"accel {accel:.0f}; they are skipped: " + ", ".join(sorted({fmt(s['speed']) for s in skipped}, key=float)))

    est = sum(s["n"] * s["T"] + args.settle + 2.0 for s in segs if s["valid"])
    vmax = max(speeds)
    print(f"\nPrinter: {info['kinematics']}, rotation_distance {info['rotation_distance']}, "
          f"{info['full_steps']} full steps, accel {accel:.0f} mm/s²")
    print(f"Accelerometer: {chip if use_accel else 'off'}   Microphone: {'on' if args.mic else 'off'}")
    print(f"A/B drivers: {drv_label}" + ("  (set for this run only)" if want else ""))
    print(f"{len(angles)} angles x {len(speeds)} speeds, path {args.length} mm around "
          f"({center[0]:.0f},{center[1]:.0f}), Z {args.z}. Estimated time: {est / 60:.1f} min\n")
    print(" angle  speed  motorA  motorB  stepA_Hz stepB_Hz passes")
    for s in segs:
        print(f" {s['angle']:5g} {s['speed']:6g} {s['motor_a']:7.0f} {s['motor_b']:7.0f} "
              f"{s['step_hz_a']:8.0f} {s['step_hz_b']:8.0f} {s['n']:6d}" + ("  skip" if not s["valid"] else ""))

    if args.dry_run:
        first = next((s for s in segs if s["valid"]), None)
        if first:
            print("\nExample G-code for the first segment:\n" + seg_moves(first)[:600])
        if drv_apply:
            print("\nDriver G-code before the run:\n" + drv_apply + "\nand after it:\n" + drv_restore)
        return

    # ---- printer state checks
    if info["state"] in ("printing", "paused"):
        sys.exit(f"Printer is {info['state']}; run the sweep when it is idle.")
    if "x" not in info["homed_axes"] or "y" not in info["homed_axes"] or "z" not in info["homed_axes"]:
        if not args.home:
            sys.exit("Printer is not homed. Home it first, or add --home to run G28.")
    if info["extruder_temp"] > 45:
        print(f"WARNING: hotend is {info['extruder_temp']:.0f} °C, its fan shakes the toolhead. Let it cool for clean data.")

    if not args.yes:
        input(f"\nThe toolhead will move at up to {vmax:g} mm/s with {accel:.0f} mm/s². "
              "Clear the bed, keep a hand near the power switch, then press Enter (Ctrl-C to abort) ")

    run_id = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.abspath(args.out or os.path.join("sweeps", run_id))
    os.makedirs(out, exist_ok=True)
    tag = f"nsw{run_id[-6:]}"  # short, alphanumeric NAME prefix for ACCELEROMETER_MEASURE
    session = {"version": 1, "run_id": run_id, "tag": tag, "created": dt.datetime.now().isoformat(),
               "args": {k: v for k, v in vars(args).items() if k != "func"}, "printer": info, "accel": accel, "center": center,
               "length": args.length, "chip": chip if use_accel else None,
               "mic": None, "baseline": {}, "segments": [],
               "driver": {"configured": info["drivers"], "applied": want, "label": drv_label}}

    rec = None
    if args.mic:
        dev = None if args.mic == "default" else (int(args.mic) if args.mic.isdigit() else args.mic)
        rec = Recorder(dev, args.samplerate, args.mic_channel)
        rec.start()
        session["mic"] = {"file": "recording.wav", "samplerate": rec.sr}

    def mono_rel(t):
        return None if rec is None else t - rec.t0

    measuring = None
    try:
        if args.home and "xyz" not in "".join(sorted(info["homed_axes"])):
            print("Homing ...")
            mr.gcode("G28")
        z = max(args.z, mr.query("toolhead")["toolhead"]["position"][2])
        mr.gcode(f"G90\nG1 Z{z:.2f} F900\nG1 X{center[0]:.2f} Y{center[1]:.2f} F{args.travel * 60:.0f}\nM400")
        mr.gcode(test_limits_gcode(info, vmax * 1.05, accel))
        if drv_apply:
            print(f"Setting A/B drivers: {drv_label}")
            mr.gcode(drv_apply + "\nG4 P1000")  # let StealthChop settle its PWM before the baseline

        # ---- baseline (machine idle, motors energised)
        print("Baseline: 3 s idle ...")
        t_a = time.monotonic()
        if use_accel:
            name = f"{tag}_base"
            mr.gcode(f"ACCELEROMETER_MEASURE CHIP={chip} NAME={name}\nG4 P3000\nM400\nACCELEROMETER_MEASURE CHIP={chip} NAME={name}")
            session["baseline"]["accel_name"] = name
        else:
            mr.gcode("G4 P3000\nM400")
        t_b = time.monotonic()
        if rec:
            session["baseline"]["mic"] = [[mono_rel(t_a) + 0.3, mono_rel(t_b) - 0.1]]

        valid = [s for s in segs if s["valid"]]
        for i, s in enumerate(valid, 1):
            name = f"{tag}_{s['name']}"
            pre = f"G1 X{s['p1'][0]:.3f} Y{s['p1'][1]:.3f} F{args.travel * 60:.0f}\nM400\nG4 P{int(args.settle * 1000)}"
            if use_accel:
                pre += f"\nACCELEROMETER_MEASURE CHIP={chip} NAME={name}"
                measuring = name
            mr.gcode(pre)
            t0 = time.monotonic()
            mr.gcode(seg_moves(s) + "\nM400")
            t1 = time.monotonic()
            pt_end = mr.query("toolhead")["toolhead"]["print_time"]  # end of the last move, print-time clock
            if use_accel:
                mr.gcode(f"ACCELEROMETER_MEASURE CHIP={chip} NAME={name}")
                measuring = None
            wall = t1 - t0
            if wall > s["n"] * s["T"] + 1.5:
                s["flags"].append("slower_than_planned")
            rec_s = dict(s, accel_name=name if use_accel else None, print_time_end=pt_end,
                         mic_end=mono_rel(t1), wall_s=round(wall, 3))
            session["segments"].append(rec_s)
            save_session(out, session)  # keep timing on disk even if a later step fails
            print(f"[{i:3d}/{len(valid)}] {s['angle']:5g}°  {s['speed']:5g} mm/s  "
                  f"A {s['motor_a']:6.0f}  B {s['motor_b']:6.0f}  {wall:5.1f} s"
                  + (f"  {','.join(s['flags'])}" if s["flags"] else ""))
            if rec:
                time.sleep(0.3)  # short quiet gap between segments for the audio
    except KeyboardInterrupt:
        print("\nInterrupted, saving what was measured.")
    finally:
        try:
            if measuring:
                mr.gcode(f"M400\nACCELEROMETER_MEASURE CHIP={chip} NAME={measuring}")
            mr.gcode(restore_limits_gcode(info))
            if drv_apply:
                mr.gcode(drv_restore)
                print("A/B driver settings restored.")
            mr.gcode(f"G1 X{center[0]:.2f} Y{center[1]:.2f} F{args.travel * 60:.0f}")
            print("Velocity and acceleration limits restored.")
        except Exception as e:  # keep going so the data is saved
            print(f"WARNING: could not restore limits/drivers ({e}). Run: {restore_limits_gcode(info)}"
                  + (f"\n{drv_restore}" if drv_apply else "") + "\nor restart Klipper.")
        if rec:
            audio = rec.stop()
            write_wav(os.path.join(out, "recording.wav"), audio, rec.sr)
            session["mic"]["overflows"] = rec.overflows
        for s in segs:
            if not s["valid"]:
                session["segments"].append(dict(s, accel_name=None, print_time_end=None, mic_end=None))
        save_session(out, session)

    if use_accel:
        fetch_accel_files(session, out, args.ssh, args.host)
    print()
    analyze(out, guard=args.guard, cal_db=args.cal_db)


def save_session(out, session):
    tmp = os.path.join(out, "session.json.tmp")
    with open(tmp, "w") as f:
        json.dump(session, f, indent=1, default=str)
    os.replace(tmp, os.path.join(out, "session.json"))


def fetch_accel_files(session, out, ssh, host):
    dest = os.path.join(out, "accel")
    os.makedirs(dest, exist_ok=True)
    pattern = f"/tmp/*-{session['tag']}_*.csv"
    time.sleep(1.0)  # Klipper writes the last file in the background
    local = glob.glob(pattern)
    if local:  # running on the printer's host itself
        for p in local:
            with open(p, "rb") as src, open(os.path.join(dest, os.path.basename(p)), "wb") as dst:
                dst.write(src.read())
        print(f"Copied {len(local)} accelerometer files from /tmp.")
        return
    # Bare host by default, so the user from ~/.ssh/config (or the local login name) applies.
    target = ssh or (host.split("//")[-1].split(":")[0] if host else None)
    cmd = ["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"{target}:{pattern}", dest + "/"]
    print("Fetching accelerometer files: " + " ".join(cmd))
    try:
        subprocess.run(cmd, check=True, timeout=120)
    except Exception as e:
        print(f"Could not copy the files ({e}).\nCopy them yourself, then re-run the analysis:\n"
              f"  scp '<user>@<printer>:{pattern}' '{dest}/'\n"
              f"  python3 {os.path.basename(__file__)} analyze '{out}'")


# --------------------------------------------------------------------------- analysis
def welch_sum(x: np.ndarray, fs: float, nper: int):
    """Sum of one-sided periodograms (Hann, 50 % overlap) and the frame count."""
    if len(x) < nper:
        return None, None, 0
    w = np.hanning(nper)
    step = nper // 2
    nfr = 1 + (len(x) - nper) // step
    idx = np.arange(nper)[None, :] + step * np.arange(nfr)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)
    p = np.abs(np.fft.rfft(fr * w, axis=1)) ** 2 / (fs * np.sum(w * w))
    p[:, 1:-1] *= 2
    return np.fft.rfftfreq(nper, 1 / fs), p.sum(axis=0), nfr


def a_weight_power(f: np.ndarray) -> np.ndarray:
    f2 = f * f
    ra = (12194.0 ** 2 * f2 * f2) / ((f2 + 20.6 ** 2) * np.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2)) * (f2 + 12194.0 ** 2))
    return (ra * 10 ** (2.0 / 20)) ** 2


def load_accel_csv(path):
    d = np.loadtxt(path, delimiter=",", comments="#", ndmin=2)
    return d[:, 0], d[:, 1:4]


def accel_metrics(t, xyz, windows):
    """RMS vibration (mm/s²) over the cruise windows, plus the dominant frequency."""
    parts = []
    for a, b in windows:
        m = (t >= a) & (t <= b)
        if m.sum() >= 16:
            d = xyz[m]
            parts.append(d - d.mean(axis=0))
    if not parts:
        return None
    fs = (len(t) - 1) / (t[-1] - t[0])
    sq = sum(float((p ** 2).sum()) for p in parts)
    cnt = sum(len(p) for p in parts)
    shortest = min(len(p) for p in parts)
    nper = 2 ** int(math.log2(max(16, min(256, shortest))))
    acc, frames, freqs = None, 0, None
    for p in parts:
        for ax in range(3):
            freqs, ps, nf = welch_sum(p[:, ax], fs, nper)
            if nf:
                acc = ps if acc is None else acc + ps
                frames += nf
    peak = None
    if acc is not None:
        band = freqs >= 10
        peak = float(freqs[band][np.argmax(acc[band])])
    return {"rms": math.sqrt(sq / cnt), "peak_hz": peak, "seconds": cnt / fs, "fs": fs}


def mic_metrics(audio, sr, windows, cal_db, nper=4096):
    acc, frames, freqs, clipped = None, 0, None, False
    for a, b in windows:
        i0, i1 = int(a * sr), int(b * sr)
        if i0 < 0 or i1 > len(audio) or i1 - i0 < nper:
            continue
        x = audio[i0:i1]
        clipped |= bool(np.max(np.abs(x)) > 0.999)
        freqs, ps, nf = welch_sum(x, sr, nper)
        acc = ps if acc is None else acc + ps
        frames += nf
    if acc is None:
        return None
    psd = acc / frames
    df = freqs[1] - freqs[0]
    band = freqs >= 20
    pa = float(np.sum(psd[band] * a_weight_power(freqs[band])) * df)
    pz = float(np.sum(psd[band]) * df)
    to_db = lambda p: 10 * math.log10(max(p, 1e-20)) + 3.01 + cal_db  # full-scale sine = 0 dB
    pk = (freqs >= 60) & (freqs <= 8000)
    peak = float(freqs[pk][np.argmax(psd[pk] * a_weight_power(freqs[pk]))])
    return {"dba": to_db(pa), "dbz": to_db(pz), "peak_hz": peak, "clipped": clipped}


def analyze(out, guard=0.04, cal_db=0.0):
    with open(os.path.join(out, "session.json")) as f:
        session = json.load(f)
    segs = session["segments"]
    tag = session["tag"]
    accel_dir = os.path.join(out, "accel")

    def accel_file(name):
        hits = glob.glob(os.path.join(accel_dir, f"*-{name}.csv"))
        return hits[0] if hits else None

    base_vib = None
    if session.get("chip"):
        bf = accel_file(session["baseline"].get("accel_name", f"{tag}_base"))
        if bf:
            t, xyz = load_accel_csv(bf)
            m = accel_metrics(t, xyz, [(t[0] + 0.3, t[-1] - 0.3)])
            base_vib = m["rms"] if m else None

    audio = sr = None
    base_dba = None
    if session.get("mic"):
        audio, sr = read_wav(os.path.join(out, session["mic"]["file"]))
        bw = session["baseline"].get("mic")
        if bw:
            mm = mic_metrics(audio, sr, bw, cal_db)
            base_dba = mm["dba"] if mm else None

    rows = []
    missing = 0
    for s in segs:
        row = {k: s[k] for k in ("angle", "speed", "motor_a", "motor_b", "step_hz_a", "step_hz_b", "n")}
        flags = list(s.get("flags", []))
        row.update(vib_rms=None, vib_x_base=None, vib_peak_hz=None, dba=None, dba_over_bg=None, sound_peak_hz=None)
        if s.get("valid") and s.get("print_time_end") is not None and session.get("chip"):
            p = accel_file(s["accel_name"])
            if not p:
                missing += 1
                flags.append("no_accel_file")
            else:
                t, xyz = load_accel_csv(p)
                wins = cruise_windows(s, s["print_time_end"], guard)
                if t[0] > wins[0][0] + 0.02 or t[-1] < wins[-1][1] - 0.02:
                    flags.append("partial_data")
                m = accel_metrics(t, xyz, wins)
                if m:
                    row["vib_rms"] = round(m["rms"], 1)
                    row["vib_peak_hz"] = round(m["peak_hz"], 1) if m["peak_hz"] else None
                    if base_vib:
                        row["vib_x_base"] = round(m["rms"] / base_vib, 2)
                else:
                    flags.append("no_accel_samples")
        if s.get("valid") and audio is not None and s.get("mic_end") is not None:
            wins = cruise_windows(s, s["mic_end"], max(guard, 0.08))
            mm = mic_metrics(audio, sr, wins, cal_db)
            if mm:
                row["dba"] = round(mm["dba"], 1)
                row["sound_peak_hz"] = round(mm["peak_hz"])
                if base_dba is not None:
                    row["dba_over_bg"] = round(mm["dba"] - base_dba, 1)
                    if mm["dba"] - base_dba < 3:
                        flags.append("near_background")
                if mm["clipped"]:
                    flags.append("clipped")
        row["flags"] = ";".join(flags)
        rows.append(row)

    if missing:
        print(f"WARNING: {missing} accelerometer files missing in {accel_dir}")

    cols = ["angle", "speed", "motor_a", "motor_b", "step_hz_a", "step_hz_b", "n", "vib_rms", "vib_x_base",
            "vib_peak_hz", "dba", "dba_over_bg", "sound_peak_hz", "flags"]
    with open(os.path.join(out, "results.csv"), "w") as f:
        f.write(",".join(cols) + "\n")
        for r in rows:
            f.write(",".join("" if r[c] is None else str(r[c]) for c in cols) + "\n")

    meta = {"base_vib": base_vib, "base_dba": base_dba, "cal_db": cal_db, "session": session}
    path = os.path.join(out, "report.html")
    with open(path, "w") as f:
        f.write(render_report(rows, meta))
    print_summary(rows, base_vib, base_dba)
    print(f"\nResults: {os.path.join(out, 'results.csv')}\nReport:  {path}")


def best_speeds(rows, key):
    by_angle, by_speed = {}, {}
    for r in rows:
        if r[key] is None:
            continue
        by_angle.setdefault(r["angle"], []).append((r[key], r["speed"]))
        by_speed.setdefault(r["speed"], []).append(r[key])
    per_angle = {a: sorted(v)[:3] for a, v in by_angle.items()}
    n_ang = len(by_angle)
    worst = sorted((max(v), sp) for sp, v in by_speed.items() if len(v) == n_ang)
    return per_angle, worst[:5]


# Slicer feature groups: a speed set in OrcaSlicer applies to all of these directions.
GROUPS = [("Walls", (0.0, 90.0)), ("Surfaces / solid infill", (45.0, 135.0))]


def group_best(rows, key, angles, top=5):
    """Speeds ranked by their worst value over the given angles (all angles must be measured)."""
    by_speed = {}
    for r in rows:
        if r[key] is not None and r["angle"] in angles:
            by_speed.setdefault(r["speed"], {})[r["angle"]] = r[key]
    return sorted((max(v.values()), sp) for sp, v in by_speed.items() if len(v) == len(angles))[:top]


def active_groups(rows, key):
    present = {r["angle"] for r in rows if r[key] is not None}
    return [(name, angs) for name, angs in GROUPS if set(angs) <= present]


def print_summary(rows, base_vib, base_dba):
    for key, unit, label in (("vib_rms", "mm/s²", "Vibration"), ("dba", "dB(A)", "Sound")):
        if not any(r[key] is not None for r in rows):
            continue
        per_angle, worst = best_speeds(rows, key)
        print(f"\n{label} - lowest {unit} per angle:")
        for a in sorted(per_angle):
            print(f"  {a:5g}°: " + ", ".join(f"{sp:g} mm/s ({v:.1f})" for v, sp in per_angle[a]))
        for name, angs in active_groups(rows, key):
            best = group_best(rows, key, angs)
            print(f"  {name} ({'/'.join(f'{a:g}°' for a in angs)}): "
                  + ", ".join(f"{sp:g} ({v:.1f})" for v, sp in best))
        if worst:
            print(f"  Best speeds in every direction (worst angle): "
                  + ", ".join(f"{sp:g} ({v:.1f})" for v, sp in worst[:3]))


# --------------------------------------------------------------------------- report
SERIES = [("#257de0", "#338ced"), ("#f47230", "#e76624"), ("#00b894", "#00a888"), ("#f2a600", "#d28e05"),
          ("#ee7fac", "#e24d8b"), ("#008a17", "#0aac23"), ("#6a4ce2", "#9887ef"), ("#ec4647", "#eb6263")]
SEQ_LIGHT = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
SEQ_DARK = ["#0e3d7e", "#0f4a96", "#1757ac", "#1b64be", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"]


def nice_ticks(lo, hi, target=5):
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / target
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if raw <= m * mag)
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 0.5:
        ticks.append(round(v, 10))
        v += step
    return ticks


def tip(lines):
    return html.escape("\n".join(lines), quote=True)


def line_chart(rows, key, unit, angles, speeds):
    W, H, ml, mr_, mt, mb = 760, 340, 56, 64, 16, 44
    pw, ph = W - ml - mr_, H - mt - mb
    vals = [r[key] for r in rows if r[key] is not None]
    yt = nice_ticks(min(vals), max(vals))
    y0, y1 = yt[0], yt[-1]
    xs0, xs1 = min(speeds), max(speeds)
    X = lambda v: ml + (v - xs0) / ((xs1 - xs0) or 1) * pw
    Y = lambda v: mt + ph - (v - y0) / ((y1 - y0) or 1) * ph
    g = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="{html.escape(unit)} versus speed per angle">']
    for t in yt:
        g.append(f'<line class="grid" x1="{ml}" x2="{ml + pw}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                 f'<text class="tick" x="{ml - 8}" y="{Y(t) + 4:.1f}" text-anchor="end">{t:g}</text>')
    g.append(f'<line class="axis" x1="{ml}" x2="{ml + pw}" y1="{mt + ph}" y2="{mt + ph}"/>')
    step = max(1, math.ceil(len(speeds) / 12))
    for sp in speeds[::step]:
        g.append(f'<text class="tick" x="{X(sp):.1f}" y="{mt + ph + 18}" text-anchor="middle">{sp:g}</text>')
    g.append(f'<text class="axtitle" x="{ml + pw / 2}" y="{H - 6}" text-anchor="middle">speed (mm/s)</text>')
    g.append(f'<text class="axtitle" x="14" y="{mt + ph / 2}" transform="rotate(-90 14 {mt + ph / 2})" text-anchor="middle">{html.escape(unit)}</text>')
    ends = []
    for i, a in enumerate(angles):
        pts = sorted((r["speed"], r[key], r) for r in rows if r["angle"] == a and r[key] is not None)
        if not pts:
            continue
        cls = f"s{i % 8}"
        d = " ".join(f"{'M' if j == 0 else 'L'}{X(sp):.1f},{Y(v):.1f}" for j, (sp, v, _) in enumerate(pts))
        g.append(f'<path class="line {cls}" d="{d}"/>')
        for sp, v, r in pts:
            t = tip([f"{a:g}° at {sp:g} mm/s", f"{v:g} {unit}", f"motor A {r['motor_a']:g} · B {r['motor_b']:g} mm/s",
                     f"full-step A {r['step_hz_a']:g} Hz · B {r['step_hz_b']:g} Hz"])
            g.append(f'<circle class="dot {cls}" cx="{X(sp):.1f}" cy="{Y(v):.1f}" r="4"/>'
                     f'<circle class="hit" cx="{X(sp):.1f}" cy="{Y(v):.1f}" r="11" data-tip="{t}"/>')
        ends.append([Y(pts[-1][1]), f"{a:g}°", cls])
    ends.sort()
    for j in range(1, len(ends)):
        ends[j][0] = max(ends[j][0], ends[j - 1][0] + 13)
    for y, lab, cls in ends:
        g.append(f'<text class="endlab" x="{ml + pw + 8}" y="{y + 4:.1f}">{lab}</text>'
                 f'<rect class="sw {cls}" x="{ml + pw + 2}" y="{y - 1:.1f}" width="4" height="2"/>')
    g.append("</svg>")
    legend = "".join(f'<span class="lg"><i class="s{i % 8}"></i>{a:g}°</span>' for i, a in enumerate(angles))
    return f'<div class="legend">{legend}</div>' + "".join(g)


def heatmap(rows, key, unit, angles, speeds):
    vals = [r[key] for r in rows if r[key] is not None]
    lo, hi = min(vals), max(vals)
    W, ml, mt, ch = 760, 56, 8, 30
    cw = (W - ml - 10) / len(speeds)
    H = mt + ch * len(angles) + 40
    look = {(r["angle"], r["speed"]): r for r in rows}
    g = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="{html.escape(unit)} heatmap">']
    for i, a in enumerate(angles):
        y = mt + i * ch
        g.append(f'<text class="tick" x="{ml - 8}" y="{y + ch / 2 + 4}" text-anchor="end">{a:g}°</text>')
        for j, sp in enumerate(speeds):
            r = look.get((a, sp))
            x = ml + j * cw
            if not r or r[key] is None:
                g.append(f'<rect class="empty" x="{x + 1:.1f}" y="{y + 1}" width="{cw - 2:.1f}" height="{ch - 2}" rx="3"/>')
                continue
            q = 0 if hi == lo else min(8, int((r[key] - lo) / (hi - lo) * 9))
            t = tip([f"{a:g}° at {sp:g} mm/s", f"{r[key]:g} {unit}", f"motor A {r['motor_a']:g} · B {r['motor_b']:g} mm/s"])
            g.append(f'<rect class="q{q}" x="{x + 1:.1f}" y="{y + 1}" width="{cw - 2:.1f}" height="{ch - 2}" rx="3" data-tip="{t}"/>')
    step = max(1, math.ceil(len(speeds) / 12))
    for j, sp in enumerate(speeds):
        if j % step == 0:
            g.append(f'<text class="tick" x="{ml + (j + 0.5) * cw:.1f}" y="{mt + ch * len(angles) + 16}" text-anchor="middle">{sp:g}</text>')
    g.append(f'<text class="axtitle" x="{ml + (W - ml) / 2}" y="{H - 4}" text-anchor="middle">speed (mm/s)</text>')
    g.append("</svg>")
    scale = "".join(f'<i class="q{k}"></i>' for k in range(9))
    return (g and "".join(g)) + f'<div class="scale"><span>{lo:g}</span>{scale}<span>{hi:g} {html.escape(unit)}</span><em>left = lower = better</em></div>'


def recommendations(rows, key, unit):
    per_angle, worst = best_speeds(rows, key)
    items = "".join(f"<li><b>{a:g}°</b>: " + ", ".join(f"{sp:g} mm/s <span class=dim>({v:g})</span>" for v, sp in per_angle[a]) + "</li>"
                    for a in sorted(per_angle))
    allr = ""
    if worst:
        allr = ("<p><b>Best speeds in every direction</b> (ranked by the worst angle at that speed): "
                + ", ".join(f"<b>{sp:g} mm/s</b> <span class=dim>(worst {v:g} {html.escape(unit)})</span>" for v, sp in worst[:3]) + "</p>")
    grp = ""
    for name, angs in active_groups(rows, key):
        best = group_best(rows, key, angs)
        grp += (f"<p><b>{html.escape(name)}</b> <span class=dim>({'/'.join(f'{a:g}°' for a in angs)}, ranked by the worse of the two)</span>: "
                + ", ".join(f"<b>{sp:g} mm/s</b> <span class=dim>({v:g})</span>" for v, sp in best) + "</p>")
    return grp + allr + f"<p>Lowest per angle:</p><ul>{items}</ul>"


def render_report(rows, meta):
    s = meta["session"]
    angles = sorted({r["angle"] for r in rows})
    speeds = sorted({r["speed"] for r in rows})
    sections = []
    if any(r["vib_rms"] is not None for r in rows):
        b = f" Idle baseline: {meta['base_vib']:.0f} mm/s²." if meta["base_vib"] else ""
        sections.append(("Toolhead vibration during cruise",
                         f"RMS acceleration at the toolhead (accelerometer “{html.escape(str(s.get('chip')))}”), "
                         f"measured only over the constant-speed part of each pass. Lower is better.{b}",
                         "vib_rms", "mm/s²"))
    if any(r["dba"] is not None for r in rows):
        unit = "dB(A) SPL" if meta["cal_db"] else "dB(A) re full scale"
        b = f" Background: {meta['base_dba']:.1f}." if meta["base_dba"] is not None else ""
        sections.append(("Sound level during cruise",
                         f"A-weighted level from the microphone; compare values within this run.{b}", "dba", unit))
    body = []
    for title, desc, key, unit in sections:
        body.append(f"<section><h2>{html.escape(title)}</h2><p class=dim>{desc}</p>"
                    f"{recommendations(rows, key, unit)}"
                    f"<h3>By speed</h3>{line_chart(rows, key, unit, angles, speeds)}"
                    f"<h3>Angle × speed</h3>{heatmap(rows, key, unit, angles, speeds)}</section>")
    cols = [("angle", "angle °"), ("speed", "speed"), ("motor_a", "motor A mm/s"), ("motor_b", "motor B mm/s"),
            ("step_hz_a", "step A Hz"), ("step_hz_b", "step B Hz"), ("vib_rms", "vib mm/s²"), ("vib_x_base", "× idle"),
            ("vib_peak_hz", "vib peak Hz"), ("dba", "dB(A)"), ("dba_over_bg", "over bg"), ("sound_peak_hz", "sound peak Hz"),
            ("flags", "flags")]
    used = [c for c in cols if any(r[c[0]] not in (None, "") for r in rows) or c[0] in ("angle", "speed")]
    table = ("<table><thead><tr>" + "".join(f"<th>{h}</th>" for _, h in used) + "</tr></thead><tbody>"
             + "".join("<tr>" + "".join(f"<td>{'' if r[k] is None else html.escape(str(r[k]))}</td>" for k, _ in used) + "</tr>"
                       for r in rows) + "</tbody></table>")
    p = s["printer"]
    drv = s.get("driver", {}).get("label")
    drv = f" · A/B drivers: {html.escape(drv)}" if drv else ""
    return html_page(f"Vibration sweep {s['run_id']}", f"""<h1>Vibration sweep · {html.escape(s['run_id'])}</h1>
<p class="dim">{len(angles)} angles × {len(speeds)} speeds · path {s['length']:g} mm · accel {s['accel']:.0f} mm/s² ·
rotation_distance {p['rotation_distance']:g}, {p['full_steps']} full steps/rev · CoreXY motor A = X+Y, B = X−Y.
At 45° motor B stands still and A runs at 1.41× speed; at 135° it is the other way round.{drv}</p>
{''.join(body)}
<section><details><summary>Data table</summary>{table}</details></section>
""")


def html_page(title, content):
    light_series = "".join(f".s{i}{{--c:{l}}}" for i, (l, _) in enumerate(SERIES))
    dark_series = "".join(f".s{i}{{--c:{d}}}" for i, (_, d) in enumerate(SERIES))
    light_q = "".join(f".q{i}{{fill:{c};background:{c}}}" for i, c in enumerate(SEQ_LIGHT))
    dark_q = "".join(f".q{i}{{fill:{c};background:{c}}}" for i, c in enumerate(SEQ_DARK))
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
:root{{--bg:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e7e7e7;--axis:#c2c2c2;--empty:#f0f0f0}}
{light_series}{light_q}
@media (prefers-color-scheme:dark){{:root{{--bg:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--empty:#222}}{dark_series}{dark_q}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 -apple-system,system-ui,sans-serif}}
main{{max-width:820px;margin:0 auto;padding:24px}} section{{background:var(--surface);border-radius:10px;padding:16px 20px;margin:16px 0}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:0 0 4px}} h3{{font-size:14px;margin:18px 0 6px;color:var(--ink2)}}
.dim{{color:var(--ink2)}} .chart{{width:100%;height:auto;display:block}}
.grid{{stroke:var(--grid);stroke-width:1}} .axis{{stroke:var(--axis);stroke-width:1}}
.tick,.endlab{{fill:var(--ink2);font-size:11px}} .axtitle{{fill:var(--ink2);font-size:11px}}
.line{{fill:none;stroke:var(--c);stroke-width:2;stroke-linejoin:round}} .dot{{fill:var(--c);stroke:var(--surface);stroke-width:2}}
.sw{{fill:var(--c)}} .hit{{fill:transparent;cursor:crosshair}} .hit:hover+*{{}}
.empty{{fill:var(--empty)}} rect[data-tip]:hover{{stroke:var(--ink);stroke-width:1.5}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;margin:4px 0 6px;color:var(--ink2);font-size:12px}}
.lg i{{display:inline-block;width:10px;height:10px;border-radius:3px;background:var(--c);margin-right:5px;vertical-align:-1px}}
.scale{{display:flex;align-items:center;gap:2px;font-size:11px;color:var(--ink2);margin-top:4px}}
.scale i{{width:22px;height:10px;border-radius:2px}} .scale span{{margin:0 6px}} .scale em{{margin-left:10px}}
table{{border-collapse:collapse;font-size:12px;width:100%}} th,td{{padding:3px 6px;text-align:right;border-bottom:1px solid var(--grid)}}
th{{color:var(--ink2);font-weight:600}} td:last-child,th:last-child{{text-align:left}} .cmp td,.cmp th{{text-align:left;vertical-align:top}}
#tip{{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--axis);border-radius:6px;
padding:6px 8px;font-size:12px;white-space:pre;display:none;box-shadow:0 2px 8px rgba(0,0,0,.15)}}
summary{{cursor:pointer;font-weight:600}}
</style></head><body><main>
{content}
</main><div id="tip"></div>
<script>
const tip=document.getElementById('tip');
document.addEventListener('mousemove',e=>{{const t=e.target.closest('[data-tip]');
if(!t){{tip.style.display='none';return}}tip.textContent=t.dataset.tip;tip.style.display='block';
const x=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8);tip.style.left=x+'px';tip.style.top=(e.clientY+14)+'px'}});
</script></body></html>"""



# --------------------------------------------------------------------------- compare runs
def load_run(folder):
    with open(os.path.join(folder, "session.json")) as f:
        session = json.load(f)
    rows = []
    with open(os.path.join(folder, "results.csv")) as f:
        cols = f.readline().strip().split(",")
        for line in f:
            r = dict(zip(cols, line.rstrip("\n").split(",")))
            for k in cols:
                if k != "flags":
                    r[k] = float(r[k]) if r.get(k) not in (None, "") else None
            rows.append(r)
    return session, rows


def compare_chart(runs, key, unit, angle):
    """One angle: vibration vs speed, one line per run."""
    W, H, ml, mr_, mt, mb = 760, 300, 56, 110, 16, 44
    pw, ph = W - ml - mr_, H - mt - mb
    series = []
    for i, (label, rows) in enumerate(runs):
        pts = sorted((r["speed"], r[key], r) for r in rows if r["angle"] == angle and r[key] is not None)
        if pts:
            series.append((i, label, pts))
    if not series:
        return ""
    vals = [v for _, _, pts in series for _, v, _ in pts]
    speeds = sorted({sp for _, _, pts in series for sp, _, _ in pts})
    yt = nice_ticks(min(0, min(vals)), max(vals))
    y0, y1 = yt[0], yt[-1]
    xs0, xs1 = speeds[0], speeds[-1]
    X = lambda v: ml + (v - xs0) / ((xs1 - xs0) or 1) * pw
    Y = lambda v: mt + ph - (v - y0) / ((y1 - y0) or 1) * ph
    g = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="{angle:g} degrees: {html.escape(unit)} versus speed per run">']
    for t in yt:
        g.append(f'<line class="grid" x1="{ml}" x2="{ml + pw}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                 f'<text class="tick" x="{ml - 8}" y="{Y(t) + 4:.1f}" text-anchor="end">{t:g}</text>')
    g.append(f'<line class="axis" x1="{ml}" x2="{ml + pw}" y1="{mt + ph}" y2="{mt + ph}"/>')
    for t in nice_ticks(xs0, xs1, 8):
        if xs0 <= t <= xs1:
            g.append(f'<text class="tick" x="{X(t):.1f}" y="{mt + ph + 18}" text-anchor="middle">{t:g}</text>')
    g.append(f'<text class="axtitle" x="{ml + pw / 2}" y="{H - 6}" text-anchor="middle">speed (mm/s)</text>')
    g.append(f'<text class="axtitle" x="14" y="{mt + ph / 2}" transform="rotate(-90 14 {mt + ph / 2})" text-anchor="middle">{html.escape(unit)}</text>')
    ends = []
    for i, label, pts in series:
        cls = f"s{i % 8}"
        d = " ".join(f"{'M' if j == 0 else 'L'}{X(sp):.1f},{Y(v):.1f}" for j, (sp, v, _) in enumerate(pts))
        g.append(f'<path class="line {cls}" d="{d}"/>')
        for sp, v, r in pts:
            t = tip([f"{label}", f"{angle:g}° at {sp:g} mm/s: {v:g} {unit}",
                     f"motor A {r['motor_a']:g} · B {r['motor_b']:g} mm/s"])
            g.append(f'<circle class="hit" cx="{X(sp):.1f}" cy="{Y(v):.1f}" r="7" data-tip="{t}"/>')
        ends.append([Y(pts[-1][1]), label, cls])
    ends.sort()
    for j in range(1, len(ends)):
        ends[j][0] = max(ends[j][0], ends[j - 1][0] + 13)
    if len(series) <= 4:
        for y, lab, cls in ends:
            g.append(f'<text class="endlab" x="{ml + pw + 8}" y="{y + 4:.1f}">{html.escape(lab[:16])}</text>'
                     f'<rect class="sw {cls}" x="{ml + pw + 2}" y="{y - 1:.1f}" width="4" height="2"/>')
    g.append("</svg>")
    return "".join(g)


def ratio_stats(base, other, key, angles=None):
    """Median and range of other/base over the (angle, speed) points both runs have."""
    b = {(r["angle"], r["speed"]): r[key] for r in base if r[key]}
    ratios = sorted(r[key] / b[(r["angle"], r["speed"])] for r in other
                    if r[key] and (r["angle"], r["speed"]) in b and (angles is None or r["angle"] in angles))
    if not ratios:
        return None
    q = lambda p: ratios[min(len(ratios) - 1, int(p * (len(ratios) - 1) + 0.5))]
    return {"n": len(ratios), "median": q(0.5), "p10": q(0.1), "p90": q(0.9)}


def cmd_compare(args):
    runs = []
    labels = [x.strip() for x in args.labels.split(",")] if args.labels else []
    for i, folder in enumerate(args.folders):
        session, rows = load_run(folder)
        label = labels[i] if i < len(labels) and labels[i] else \
            session.get("driver", {}).get("label") or session["run_id"]
        runs.append({"folder": folder, "session": session, "rows": rows, "label": label})
    key, unit = ("dba", "dB(A)") if args.sound else ("vib_rms", "mm/s²")
    if not all(any(r[key] is not None for r in run["rows"]) for run in runs):
        sys.exit(f"Not every run has '{key}' data.")
    angles = sorted({r["angle"] for run in runs for r in run["rows"] if r[key] is not None})
    base = runs[0]

    # ---- summary table: each run relative to the first, on shared points
    groups = [("all angles", None)] + [(n, set(a)) for n, a in GROUPS if all(x in angles for x in a)]
    head = "".join(f"<th>{html.escape(n)}</th>" for n, _ in groups)
    trs = []
    print(f"\nRelative to '{base['label']}' (median of {unit} ratios on shared points, 10–90 % range):")
    for run in runs:
        s = run["session"]
        cells = []
        line = []
        for n, angs in groups:
            st = ratio_stats(base["rows"], run["rows"], key, angs)
            if st is None:
                cells.append("<td>–</td>")
                continue
            pct = (st["median"] - 1) * 100
            cells.append(f'<td><b>{pct:+.0f} %</b> <span class=dim>({(st["p10"] - 1) * 100:+.0f}…{(st["p90"] - 1) * 100:+.0f})</span></td>')
            line.append(f"{n} {pct:+.0f} %")
        info = f"{s['run_id']} · accel {s['accel']:.0f}"
        trs.append(f'<tr><td><span class="lg"><i class="s{runs.index(run) % 8}"></i></span>{html.escape(run["label"])}'
                   f'<br><span class=dim>{html.escape(info)}</span></td>{"".join(cells)}</tr>')
        print(f"  {run['label']:<40} " + ", ".join(line))
    table = f"<table class=cmp><thead><tr><th>run</th>{head}</tr></thead><tbody>{''.join(trs)}</tbody></table>"
    accels = {round(r["session"]["accel"]) for r in runs}
    warn = ("" if len(accels) == 1 else
            f"<p><b>Note:</b> the runs used different accelerations ({', '.join(map(str, sorted(accels)))} mm/s²); "
            "earlier repeats read about 11–16 % higher at 5000 than at 3000.</p>")
    legend = "".join(f'<span class="lg"><i class="s{i % 8}"></i>{html.escape(r["label"])}</span>' for i, r in enumerate(runs))
    charts = "".join(f"<h3>{a:g}°</h3>" + compare_chart([(r["label"], r["rows"]) for r in runs], key, unit, a)
                     for a in angles)
    content = f"""<h1>Vibration sweep comparison</h1>
<p class="dim">{len(runs)} runs, {unit} during cruise, lower is better. Each run is compared with the first one
(“{html.escape(base['label'])}”) on the angle × speed points both have. Repeats of the same settings differed by
up to about ±20 % per point, with a median near 0 %, so look at the median and at whole stretches of a curve,
not at single points.</p>
<section><h2>Change against “{html.escape(base['label'])}”</h2>{warn}{table}</section>
<section><h2>By angle</h2><div class="legend">{legend}</div>{charts}</section>"""
    out = args.out or "comparison.html"
    with open(out, "w") as f:
        f.write(html_page("Vibration sweep comparison", content))
    print(f"\nReport: {os.path.abspath(out)}")


# --------------------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run the sweep on the printer")
    r.add_argument("--host", help="Moonraker address, e.g. voron.local or 192.168.1.50 (port 7125 assumed)")
    r.add_argument("--api-key", help="Moonraker API key, only if your Moonraker requires one")
    r.add_argument("--angles", default="0,30,45,60,90", help="directions in degrees, list or start:stop:step (default %(default)s)")
    r.add_argument("--speeds", help="start:stop:step or a list (default 50 to max_velocity in steps of 25)")
    r.add_argument("--length", type=float, default=150, help="path length in mm (default %(default)s)")
    r.add_argument("--cruise-time", type=float, default=2.0, help="seconds of constant speed per point (default %(default)s)")
    r.add_argument("--accel", type=float, help="acceleration for the test (default: printer max_accel)")
    r.add_argument("--travel", type=float, default=150, help="speed for moves between segments (default %(default)s)")
    r.add_argument("--center", help="X,Y centre of the test path (default: bed centre)")
    r.add_argument("--z", type=float, default=20, help="Z height during the test (default %(default)s)")
    r.add_argument("--settle", type=float, default=0.5, help="pause before each segment, s (default %(default)s)")
    r.add_argument("--chip", help="accelerometer CHIP name (default: from [resonance_tester] / config)")
    r.add_argument("--no-accel", action="store_true", help="do not use the accelerometer (microphone only)")
    r.add_argument("--ssh", help="user@host to copy accelerometer files from (default: --host, user from ~/.ssh/config)")
    r.add_argument("--mic", nargs="?", const="default", help="also record sound; optional device name/index")
    r.add_argument("--mic-channel", type=int, default=1, help="input channel to use (default 1)")
    r.add_argument("--samplerate", type=int, help="audio sample rate (default: device default)")
    r.add_argument("--cal-db", type=float, default=0.0, help="dB offset to turn mic dBFS into dB SPL")
    r.add_argument("--guard", type=float, default=0.04, help="seconds trimmed from each cruise window (default %(default)s)")
    r.add_argument("--driver", help="A/B driver settings for this run only: stealthchop, stealthchop=<motor mm/s> "
                   "(StealthChop below that motor speed, SpreadCycle above), spreadcycle, "
                   "toff=/hstrt=/hend=/tbl= (raw chopper values), "
                   "current=<A>, interpolate=0|1 (comma separated); restored afterwards")
    r.add_argument("--home", action="store_true", help="run G28 first if the printer is not homed")
    r.add_argument("--out", help="output folder (default sweeps/<timestamp>)")
    r.add_argument("--dry-run", action="store_true", help="show the plan only, move nothing")
    r.add_argument("-y", "--yes", action="store_true", help="do not ask before moving")
    r.set_defaults(func=cmd_run)

    a = sub.add_parser("analyze", help="analyse a finished sweep folder again")
    a.add_argument("folder")
    a.add_argument("--guard", type=float, default=0.04)
    a.add_argument("--cal-db", type=float, default=0.0)
    a.set_defaults(func=lambda x: analyze(x.folder, x.guard, x.cal_db))

    c = sub.add_parser("compare", help="compare finished sweeps, e.g. driver settings, in one report")
    c.add_argument("folders", nargs="+", help="sweep folders; the first one is the reference")
    c.add_argument("--labels", help="comma separated names for the runs (default: driver settings or run id)")
    c.add_argument("--sound", action="store_true", help="compare the microphone level instead of vibration")
    c.add_argument("--out", help="output HTML file (default comparison.html)")
    c.set_defaults(func=cmd_compare)

    d = sub.add_parser("devices", help="list audio input devices")
    d.set_defaults(func=cmd_devices)

    args = ap.parse_args()
    try:
        args.func(args)
    except KeyboardInterrupt:
        sys.exit("\nAborted.")
    except RuntimeError as e:
        sys.exit(f"ERROR: {e}")


if __name__ == "__main__":
    main()
