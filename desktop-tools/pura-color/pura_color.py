# SPDX-License-Identifier: Apache-2.0
"""PURA CINEMA R2 · technical BT.2020 HLG and Astra LOG R1 Resolve kit."""
import argparse
import hashlib
import itertools
import json
import math
from pathlib import Path

# The Astra transfer identifier deliberately stays the same as tools/astra_log_r1_color.mjs.
TRANSFER = "opencinecam.astra-log-r1.float.v1"
A = .17883277
B, C = 1 - 4 * A, .5 - A * math.log(4 * A)
SLOPE = 5.570237810615516
GREY = .38
IDENTITY = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
BT2020_XYZ = ((.6369580483, .1446169036, .1688809752),
              (.2627002120, .6779980715, .0593017165),
              (0., .0280726930, 1.0609850577))
XYZ_DWG = ((1.51667204, -.28147805, -.14696363),
           (-.46491710, 1.25142378, .17488461),
           (.06484905, .10913934, .76141462))
TO_709 = ((1.6604910021, -.5876411388, -.0728498633),
          (-.1245504745, 1.1328998971, -.0083494226),
          (-.0181507634, -.1005788980, 1.1187296614))
BRADFORD = ((.8951, .2664, -.1614), (-.7502, 1.7135, .0367), (.0389, -.0685, 1.0296))


def mv(m, v):
    x, y, z = v
    return tuple(a * x + b * y + c * z for a, b, c in m)


def mm(a, b):
    return tuple(zip(*(mv(a, col) for col in zip(*b))))


def inverse(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    adj = ((e*i-f*h, c*h-b*i, b*f-c*e), (f*g-d*i, a*i-c*g, c*d-a*f),
           (d*h-e*g, b*g-a*h, a*e-b*d))
    det = sum(row[0] * v for row, v in zip(adj, m[0]))
    if abs(det) < 1e-12:
        raise ValueError("Degenerate calibration matrix")
    return tuple(tuple(x / det for x in row) for row in adj)


def diag(values):
    return tuple(tuple(x * value for x in row) for value, row in zip(values, IDENTITY))


def xyz(x, y):
    return x / y, 1., (1. - x - y) / y


def bt2020_to_ap1():
    # Academy AP1. Adapt D65 to the ACES white before projecting onto the primaries.
    white = xyz(.32168, .33767)
    primaries = tuple(zip(xyz(.713, .293), xyz(.165, .830), xyz(.128, .044)))
    ap1_xyz = mm(primaries, diag(mv(inverse(primaries), white)))
    d65 = mv(BRADFORD, xyz(.3127, .329))
    cones = diag([w / v for w, v in zip(mv(BRADFORD, white), d65)])
    adaptation = mm(inverse(BRADFORD), mm(cones, BRADFORD))
    return mm(inverse(ap1_xyz), mm(adaptation, BT2020_XYZ))


def hlg_decode(code):
    v = abs(code)
    lin = v*v/3 if v <= .5 else (math.exp((v - C)/A) + B)/12
    return math.copysign(lin, code)


def hlg_encode(x):
    v = abs(x)
    return math.copysign(math.sqrt(3*v) if v <= 1/12 else A*math.log(12*v-B)+C, x)


def encode(x):
    if x < 0:
        return .095 - .02 * math.log1p(-x * SLOPE / .02)
    if x < .008:
        return .095 + SLOPE * x
    return .11770578833655286 * math.log(x + .013131196250227292) + .5935536972214088


def decode(code):
    if code < .095:
        return -(.02 / SLOPE) * math.expm1((.095 - code) / .02)
    if code < .095 + .008 * SLOPE:
        return (code - .095) / SLOPE
    return math.exp((code - .5935536972214088) / .11770578833655286) - .013131196250227292


def di(x):
    return 10.44426855*x if x <= .00262409 else (math.log2(x+.0075)+7)*.07329248


def cct(x):
    return 10.5402377416545*x + .0729055341958355 if x <= .0078125 else (math.log2(x)+9.72)/17.52


def view709(rgb):
    # Luminance shoulder, followed by constant-luminance radial gamut fitting.
    y = .2126*rgb[0] + .7152*rgb[1] + .0722*rgb[2]
    if y <= 0:
        return (0., 0., 0.)
    t = y if y <= .5 else 1 - .25/y
    d = tuple((v-y) * t/y for v in rgb)
    scale = min(1., (1-t)/max(1e-12, max(d)), t/max(1e-12, -min(d)))
    return tuple(max(0., min(1., t + scale*v)) ** (1/2.4) for v in d)


TO_DWG = mm(XYZ_DWG, BT2020_XYZ)
TO_AP1 = bt2020_to_ap1()
DEST = {
    "AstraLog_BT2020": (IDENTITY, encode),
    "DWG_Intermediate": (TO_DWG, di),
    "ACEScct": (TO_AP1, cct),
    "Rec709_G24_VIEW": (TO_709, None),
    "HLG_BT2020": (IDENTITY, hlg_encode),
}


def transform(source, dest, grey=GREY, correction=IDENTITY):
    matrix, fn = DEST[dest]
    gain = .18 / hlg_decode(grey)
    if source == "HLG":
        matrix = mm(matrix, correction)

        def linear(v):
            return gain * hlg_decode(v)
    else:
        linear = decode
    if dest == "HLG_BT2020":
        def fn(v):
            return hlg_encode(v / gain)
    def apply(rgb):
        values = mv(matrix, map(linear, rgb))
        return tuple(map(fn, values)) if fn else view709(values)
    return apply


def dctl(source, dest, grey=GREY, correction=IDENTITY):
    # Standalone files keep the transforms usable without a shared include path.
    gain = .18 / hlg_decode(grey)
    matrix = DEST[dest][0]
    if source == "HLG":
        matrix = mm(matrix, correction)
    code = f"""// SPDX-License-Identifier: Apache-2.0
// PURA CINEMA R2 | {source} BT.2020 D65 to {dest} | HLG grey {grey:.9g}
// Input must have already been range-expanded and decoded with the correct YCbCr matrix.
"""
    if source == "HLG":
        code += f"""__DEVICE__ float pura_in(float x) {{
    float v = _fabs(x);
    float l = v <= 0.5f ? v*v/3.0f : (_expf((v-0.55991073f)/0.17883277f)+0.28466892f)/12.0f;
    return {gain:.12f}f * (x < 0.0f ? -l : l);
}}
"""
    else:
        code += """__DEVICE__ float pura_in(float x) {
    if (x < 0.095f) return -(0.02f/5.570237811f)*(_expf((0.095f-x)/0.02f)-1.0f);
    if (x < 0.095f+0.008f*5.570237811f) return (x-0.095f)/5.570237811f;
    return _expf((x-0.5935536972f)/0.1177057883f)-0.01313119625f;
}
"""
    curves = {
        "AstraLog_BT2020": """    if (x < 0.0f) return 0.095f-0.02f*_logf(1.0f-x*5.570237811f/0.02f);
    if (x < 0.008f) return 0.095f+5.570237811f*x;
    return 0.1177057883f*_logf(x+0.01313119625f)+0.5935536972f;""",
        "DWG_Intermediate": """    if (x <= 0.00262409f) return 10.44426855f*x;
    return (_log2f(x+0.0075f)+7.0f)*0.07329248f;""",
        "ACEScct": """    if (x <= 0.0078125f) return 10.54023774f*x+0.0729055342f;
    return (_log2f(x)+9.72f)/17.52f;""",
        "HLG_BT2020": f"""    float v = _fabs(x)/{gain:.12f}f;
    float e = v <= 1.0f/12.0f ? _sqrtf(3.0f*v) : 0.17883277f*_logf(12.0f*v-0.28466892f)+0.55991073f;
    return x < 0.0f ? -e : e;""",
        "Rec709_G24_VIEW": "    return _powf(_fmaxf(0.0f, _fminf(1.0f,x)), 1.0f/2.4f);",
    }
    code += "__DEVICE__ float pura_out(float x) {\n" + curves[dest] + "\n}\n"
    code += """
__DEVICE__ float3 transform(int p_Width, int p_Height, int p_X, int p_Y, float p_R, float p_G, float p_B) {
    float r = pura_in(p_R);
    float g = pura_in(p_G);
    float b = pura_in(p_B);
"""
    for ch, (a, b, c) in zip("uvw", matrix):
        code += f"    float {ch} = {a:.12f}f*r + ({b:.12f}f)*g + ({c:.12f}f)*b;\n"
    if dest.endswith("VIEW"):
        code += """    float y = 0.2126f*u + 0.7152f*v + 0.0722f*w;
    if (y <= 0.0f) return make_float3(0.0f, 0.0f, 0.0f);
    float t = y <= 0.5f ? y : 1.0f-0.25f/y;
    u = (u-y)*t/y;
    v = (v-y)*t/y;
    w = (w-y)*t/y;
    float hi = _fmaxf(1.0e-12f, _fmaxf(u, _fmaxf(v,w)));
    float lo = _fmaxf(1.0e-12f, -_fminf(u, _fminf(v,w)));
    float s = _fminf(1.0f, _fminf((1.0f-t)/hi, t/lo));
    u = t+s*u;
    v = t+s*v;
    w = t+s*w;
"""
    return code + "    return make_float3(pura_out(u), pura_out(v), pura_out(w));\n}\n"


def routes():
    for source in ("HLG", "AstraLog"):
        for dest in DEST:
            if not dest.startswith(source):
                yield source, dest


def build(folder, size, profile=None):
    folder = Path(folder)
    params = {}
    if profile:
        matrix = profile["to2020"]
        if not (len(matrix) == 3 and all(len(row) == 3 and all(abs(v) <= 8 for v in row)
                                            for row in matrix) and .01 <= profile["greyHlg"] <= .95):
            raise ValueError("Invalid profile")
        inverse(matrix)
        params = dict(grey=profile["greyHlg"], correction=matrix)
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {"transfer": TRANSFER, "profile": profile, "defaultGreyHlg": GREY,
                "cubeSize": size, "domain": [0, 1], "sha256": {}}
    grid = [i / (size-1) for i in range(size)]
    for source, dest in routes():
        section = folder / ("View" if dest.endswith("VIEW") else "Technical")
        section.mkdir(exist_ok=True)
        title = f"PURA_{source}_to_{dest}"
        file = section / f"{title}.dctl"
        file.write_text(dctl(source, dest, **params), encoding="ascii")
        fn = transform(source, dest, **params)
        cube = section / f"{title}_{size}.cube"
        with cube.open("x", encoding="ascii", newline="\n") as f:
            f.write(f'TITLE "{title}"\nLUT_3D_SIZE {size}\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n')
            for b, g, r in itertools.product(grid, repeat=3):
                f.write("%.9f %.9f %.9f\n" % fn((r, g, b)))
        for path in (file, cube):
            manifest["sha256"][path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New folder")
    parser.add_argument("--size", type=int, choices=(17, 33, 65), default=33)
    parser.add_argument("--profile", type=Path, help="Optional JSON from fit_lens.py")
    args = parser.parse_args()
    build(args.output, args.size, json.loads(args.profile.read_text(encoding="utf-8")) if args.profile else None)
