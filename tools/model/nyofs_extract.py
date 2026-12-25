"""Extract NOAA NYOFS surface currents (S-111, regular grid) into a compact JSON for the app.

Runs in GitHub Actions. Output: out/nyofs.json
  meta: source file, issue time, grid origin/spacing/size, depth, times, sample checks
  cells: [[row, col], ...] water cells kept (only those inside the app's harbor box)
  frames: one entry per hour: base64 of int8 pairs (u, v) in 0.05 kt units per kept cell
Direction convention in S-111: degrees true the current flows TOWARD.
"""
import json, os, math, base64, datetime as dt, re, urllib.request
import numpy as np, h5py

OUT = "out"
os.makedirs(OUT, exist_ok=True)
BUCKET = "https://noaa-s111-pds.s3.amazonaws.com/"
BOX = (40.48, 40.92, -74.30, -73.74)  # lat min, lat max, lon min, lon max (app map extent, roughly)
PTS = {
    "Pier 4, Brooklyn Bridge Park": (40.6985, -73.9998),
    "East River at Brooklyn Bridge": (40.7060, -73.9970),
    "Hell Gate": (40.7785, -73.9370),
    "The Battery": (40.7005, -74.0175),
    "The Narrows": (40.6070, -74.0430),
    "Kill Van Kull": (40.6450, -74.0900),
    "Harlem River, mid": (40.8300, -73.9350),
    "Fire Island Inlet": (40.6290, -73.2990),
}


def get(url, binary=False):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mwt-model"}), timeout=180) as r:
        b = r.read()
        return (b if binary else b.decode()), dict(r.headers)


def latest_key():
    now = dt.datetime.utcnow()
    for back in range(0, 3):
        d = now - dt.timedelta(days=back)
        txt, _ = get(f"{BUCKET}?list-type=2&prefix=ed1.0.1/model_forecast_guidance/nyofs/{d:%Y/%m/%d}/&max-keys=1000")
        keys = [k for k in re.findall(r"<Key>([^<]+)</Key>", txt) if "/dcf2/regional/" in k and k.endswith(".h5")]
        if keys:
            return sorted(keys)[-1]
    raise SystemExit("no NYOFS S-111 regional file found")


def attrs(o):
    out = {}
    for k, v in o.attrs.items():
        if isinstance(v, bytes):
            v = v.decode()
        elif hasattr(v, "tolist"):
            v = v.tolist()
        out[k] = v
    return out


key = latest_key()
data, hdr = get(BUCKET + key, binary=True)
open(f"{OUT}/nyofs.h5", "wb").write(data)
meta = {"source": "NOAA NOS NYOFS via S-111 (DCF2 regular grid), noaa-s111-pds on AWS", "key": key,
        "cors": {k: v for k, v in hdr.items() if k.lower().startswith("access-control")}, "fetched": dt.datetime.utcnow().isoformat() + "Z"}

with h5py.File(f"{OUT}/nyofs.h5", "r") as f:
    ra = attrs(f)
    inst = f["SurfaceCurrent"]["SurfaceCurrent.01"]
    ia = attrs(inst)
    meta["issue"] = f"{ra.get('issueDate')}T{ra.get('issueTime')}Z"
    meta["depth_m"] = ra.get("surfaceCurrentDepth")
    ox, oy = ia["gridOriginLongitude"], ia["gridOriginLatitude"]
    dx, dy = ia["gridSpacingLongitudinal"], ia["gridSpacingLatitudinal"]
    nx, ny = ia["numPointsLongitudinal"], ia["numPointsLatitudinal"]
    meta["grid"] = {"ox": ox, "oy": oy, "dx": dx, "dy": dy, "nx": nx, "ny": ny,
                    "dx_m": round(dx * 111320 * math.cos(math.radians(oy + dy * ny / 2)), 1), "dy_m": round(dy * 110540, 1)}
    groups = sorted(g for g in inst.keys() if g.startswith("Group_"))
    times, speeds, dirs = [], [], []
    for g in groups:
        tp = inst[g].attrs.get("timePoint")
        times.append(tp.decode() if isinstance(tp, bytes) else str(tp))
        v = inst[g]["values"][()]
        speeds.append(v["surfaceCurrentSpeed"].astype(np.float32))
        dirs.append(v["surfaceCurrentDirection"].astype(np.float32))
    S = np.stack(speeds)  # t, ny, nx
    D = np.stack(dirs)
    meta["times"] = times
    meta["shape"] = list(S.shape)
    fill = float(attrs(f["SurfaceCurrent"]).get("fillValue", -9999.0)) if "fillValue" in f["SurfaceCurrent"].attrs else -9999.0
    valid = (S[0] > -9000) & (S[0] < 50)
    lat = oy + np.arange(ny) * dy
    lon = ox + np.arange(nx) * dx
    LAT, LON = np.meshgrid(lat, lon, indexing="ij")
    inbox = (LAT >= BOX[0]) & (LAT <= BOX[1]) & (LON >= BOX[2]) & (LON <= BOX[3])
    keep = valid & inbox
    rows, cols = np.nonzero(keep)
    meta["cells_valid"] = int(valid.sum())
    meta["cells_kept"] = int(keep.sum())
    # sample checks
    samp = {}
    for label, (la, lo) in PTS.items():
        i, j = int(round((la - oy) / dy)), int(round((lo - ox) / dx))
        if 0 <= i < ny and 0 <= j < nx:
            win = valid[max(0, i - 1):i + 2, max(0, j - 1):j + 2]
            samp[label] = {"valid": bool(valid[i, j]), "valid_neighbors_3x3": int(win.sum()),
                           "kt_t0": None if not valid[i, j] else round(float(S[0, i, j]), 2), "dir_t0": None if not valid[i, j] else round(float(D[0, i, j]), 1)}
        else:
            samp[label] = "outside model grid"
    meta["samples"] = samp
    # quantize u,v (east, north) in 0.05 kt steps into int8
    frames = []
    for t in range(S.shape[0]):
        sp = S[t][rows, cols]
        th = np.radians(D[t][rows, cols])
        u = np.clip(np.round(sp * np.sin(th) / 0.05), -127, 127).astype(np.int8)
        v = np.clip(np.round(sp * np.cos(th) / 0.05), -127, 127).astype(np.int8)
        frames.append(base64.b64encode(np.stack([u, v], 1).tobytes()).decode())

out = {"meta": meta, "cells": np.stack([rows, cols], 1).tolist(), "frames": frames}
s = json.dumps(out, separators=(",", ":"))
open(f"{OUT}/nyofs.json", "w").write(s)
meta["json_kb"] = round(len(s) / 1024, 1)
json.dump(meta, open(f"{OUT}/meta.json", "w"), indent=1)
print(json.dumps(meta, indent=1)[:8000])
