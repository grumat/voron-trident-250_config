#!/usr/bin/env python3
"""
Generate vfa_profile_test.stl: one compact part that exercises every speed the
"0.20mm Claude @Voron" profiles change, for an A/B print against the Grumat profile.

Features (Z up, part sits on Z = 0, all printable without supports):
  - block 50 x 30 x 20 mm      straight outer walls along X and Y, flat top surface
  - half cylinder R12 on +X    curved wall sweeping through all angles (organic)
  - holes 3/4/5/6 mm           small perimeters
  - tunnel 15 x 5 mm along Y   15 mm bridge
  - two wedges on -X           45° and 60° overhangs (from vertical)
  - 0.6 mm step on top         marks the -X side so prints can be oriented alike

Needs: pip install manifold3d numpy
"""
import math
import struct
import sys

import numpy as np
from manifold3d import Manifold

L, W, H = 50.0, 30.0, 20.0       # main block
R_CYL = 12.0                     # half cylinder on +X
TUNNEL_W, TUNNEL_H = 15.0, 5.0   # bridge span x height
HOLES = [(6.0, 3.0), (13.0, 4.0), (37.0, 5.0), (44.0, 6.0)]  # (x, diameter), all at y = W/2
WEDGE_OUT = 8.0                  # how far the overhang wedges stick out


def box(x0, y0, z0, x1, y1, z1):
    return Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def wedge(y0, y1, angle_from_vertical):
    """Overhang shelf on the -X wall, flush with the top. Its underside makes
    `angle_from_vertical` with the wall (45° = classic, 60° = harder)."""
    drop = WEDGE_OUT / math.tan(math.radians(angle_from_vertical))
    pts = []
    for y in (y0, y1):
        pts += [(0.0, y, H), (-WEDGE_OUT, y, H), (0.0, y, H - drop)]
    return Manifold.hull_points(pts)


def build():
    part = box(0, 0, 0, L, W, H)
    part += Manifold.cylinder(H, R_CYL, R_CYL, 192).translate([L, W / 2, 0])
    part -= box(L / 2 - TUNNEL_W / 2, -1, 0 - 0.01, L / 2 + TUNNEL_W / 2, W + 1, TUNNEL_H)
    for x, d in HOLES:
        part -= Manifold.cylinder(H + 2, d / 2, d / 2, 64).translate([x, W / 2, -1])
    part += wedge(2.0, 12.0, 45.0)
    part += wedge(18.0, 28.0, 60.0)
    part += box(1.0, W - 4.0, H, 7.0, W - 1.0, H + 0.6)  # orientation mark, -X / +Y corner
    return part


def write_stl(path, manifold):
    mesh = manifold.to_mesh()
    v = np.asarray(mesh.vert_properties)[:, :3]
    t = np.asarray(mesh.tri_verts)
    with open(path, "wb") as f:
        f.write(b"vfa_profile_test".ljust(80, b" "))
        f.write(struct.pack("<I", len(t)))
        for a, b, c in t:
            p0, p1, p2 = v[a], v[b], v[c]
            n = np.cross(p1 - p0, p2 - p0)
            n = n / (np.linalg.norm(n) or 1)
            f.write(struct.pack("<12fH", *n, *p0, *p1, *p2, 0))
    return v, t


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "vfa_profile_test.stl"
    part = build()
    v, t = write_stl(out, part)
    lo, hi = v.min(axis=0), v.max(axis=0)
    print(f"{out}: {len(t)} triangles, volume {part.volume():.0f} mm³, genus {part.genus()}, "
          f"size {hi[0]-lo[0]:.1f} x {hi[1]-lo[1]:.1f} x {hi[2]-lo[2]:.1f} mm")
