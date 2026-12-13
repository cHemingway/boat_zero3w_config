#!/usr/bin/env python3
"""Build an rkaiq ISP21 (RK356x) IQ file for the IMX708 from a Raspberry Pi libcamera tuning file.

Usage: rpi_to_rkaiq.py [--tuning imx708_wide.json] [--template <isp21 iq>.json] [-o out.json]

Starts from a stock ISP21 IQ file of another Bayer sensor (only its structure and the parts
this script doesn't touch carry over: noise reduction, sharpening, AE strategy...) and fills in:

- sensor_calib: the IMX708 driver's gain/exposure controls (Rockchip's port takes analogue gain
  as linear x1024, exposure in lines, min 4 lines in the binned modes, frame length - 48 max);
- black level: libcamera's 16-bit black level scaled to the ISP's 12-bit BLC units;
- white balance: each Rockchip illuminant's gains, from libcamera's AWB CT curve;
- colour matrices: libcamera's CCMs interpolated to each illuminant's colour temperature, plus a
  desaturated copy for high gain;
- lens shading: libcamera's ALSC tables (16x12 Cr/Cb per CT plus luminance), resampled to the
  ISP's 17x17 vertex grid per Bayer channel for each output mode, at two vignetting strengths.

Then adds a second scene, hdr/day, for the sensor's own HDR mode (rkaiq_3A_server picks it with
RKAIQ_SCENE=hdr/day; see ../../rkaiq/patches). That mode outputs the long exposure's response
almost linearly up to where the linear mode clips, then compresses the extra highlight range into
the top codes. So AE, metering the compressed image, settles on brighter mid-tones and the image
looks flat: the HDR scene lowers the AE setpoints and adds some saturation. It also halves the
lens shading tables and puts the gain back in gamma with a soft shoulder, so the corner correction
doesn't clip those packed highlights (../../docs/hdr_tuning.md).

AWB's illuminant detection regions (uv/xy) stay as in the template: they are sensor-specific and
need Rockchip's tuning tool with raw captures to calibrate properly.
"""
import argparse, copy, json, math, os, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# libcamera's tuning for the Camera Module 3 Wide (IMX708 + its own 120 deg lens). Pass the
# Arducam B0310's own tuning file with --tuning for its lens shading.
TUNING_URL = "https://raw.githubusercontent.com/raspberrypi/libcamera/main/src/ipa/rpi/vc4/data/imx708_wide.json"
# From the rkaiq source rkaiq/build.sh builds (same commit): a 13 MP 10-bit Bayer sensor.
TEMPLATE_URL = ("https://raw.githubusercontent.com/khadas/external_camera_engine_rkaiq/"
                "88679424c1d225bcad699e84759a57108de6c8be/rkaiq/iqfiles/isp21/"
                "ov13850_ZC-OV13850R2A-V1_Largan-50064B31.json")

SENSOR_W, SENSOR_H = 4608, 2592
# Output modes of the imx708_boat driver (../imx708-dkms), as (size the ISP sees, crop of the
# full sensor the image covers: left, top, width, height).
MODES = {
    "2304x1296": (0, 0, 4608, 2592),
    "1536x864": (768, 432, 3072, 1728),
    "4608x2592": (0, 0, 4608, 2592),
}

# Rockchip's illuminant names and their colour temperatures.
ILLUMINANT_CT = {"HZ": 2300, "A": 2856, "TL84": 4000, "CWF": 4150, "D50": 5000, "D65": 6500, "D75": 7500}

# Vignetting correction strengths (%) of the two LSC tables per illuminant, and the strength
# rkaiq interpolates to by total gain: full correction amplifies corner noise, so like
# libcamera (luminance_strength 0.5) this backs off, more so in low light.
VIG_TABLES = (100, 50)
VIG_BY_GAIN = {"gains": [1, 4, 6, 8], "vig": [70, 70, 60, 50]}
LSC_MAX = 8191  # 13-bit coefficient, 1024 = 1.0
# rkaiq's sensor flip (bit 0 mirror, bit 1 flip), applied through the driver's flip controls.
# Keep 0: the driver doesn't change the Bayer order it reports for those, so colours swap. The
# boat's upside-down mount is handled by the overlay's rotation = <180> instead.
CIS_FLIP = 0
# Readout rotated 180 degrees (overlay rotation property): shading grids are in readout order.
ROTATE_180 = True
FPS = 30
# AWB is limited to daylight: the boat is outdoors, and the template's white-point regions (an
# OV13850's) took cloudy daylight for ~4000 K fluorescent, leaving a green-cyan cast. White points
# that fall in the other light sources' regions are ignored, and rkaiq's outdoor clip keeps the
# colour temperature >= 5000 K in bright light. Indoor tungsten or fluorescent light comes out
# warm or green as a result.
AWB_LIGHTS = ("D50", "D65", "D75")
# AWB damping (weight of the previous gains each update; the template's 0.7-0.9 took 30-40 s
# to settle from a cold start).
AWB_DAMP = {"dFStep": 0.05, "dFMin": 0.3, "dFMax": 0.6}
# Added to the HDR scene's AWB gains (R, Gr, Gb, B): AWB settles greener in HDR than in the
# linear mode (white walls R/G 0.85 vs 0.95, B/G 0.91 vs 0.94).
HDR_AWB_OFFSET = [0.12, 0, 0, 0.05]
# The HDR scene's changes from the normal one, tuned on an indoor scene with a window: AE
# setpoints scaled so mid-tones match the linear mode (0.6 pushed AE to 10 ms and 7x gain), and
# the colour processing block's saturation (128 = unchanged). Its contrast stays at 128: raising
# it clipped the highlights HDR had kept.
HDR_SETPOINT_SCALE = 0.75
HDR_SATURATION = 140
# Highlight headroom in HDR. The sensor packs its extra highlight range into the top codes, and
# lens shading's corner gain (up to ~3x) pushed those past the ISP's full scale, where nothing
# later can recover them (a window near a corner clipped; DRC sits before LSC and didn't help).
# So the HDR scene's LSC tables are scaled down by HDR_LSC_SCALE (AE meters before LSC, so it
# doesn't compensate), and its gamma curve puts the gain back: x / HDR_LSC_SCALE up to
# HDR_KNEE of full scale, then a smooth shoulder that fits what used to clip under the top.
HDR_LSC_SCALE = 0.5
HDR_KNEE = 0.5
# ISP21 gamma x positions (GAMMATYPE_LOG, 45 points over 12 bits).
GAMMA_X = [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 16, 20, 24, 28, 32, 40, 48, 56, 64, 80, 96, 112,
           128, 160, 192, 224, 256, 320, 384, 448, 512, 640, 768, 896, 1024, 1280, 1536, 1792,
           2048, 2560, 3072, 3584, 4095]


def fetch(path_or_url, cache_name):
    if os.path.exists(path_or_url):
        return json.load(open(path_or_url))
    cache = os.path.join(HERE, ".cache", cache_name)
    if not os.path.exists(cache):
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        print(f"Downloading {path_or_url}", file=sys.stderr)
        with urllib.request.urlopen(path_or_url) as r:
            data = r.read()
        open(cache, "wb").write(data)
    return json.load(open(cache))


def interp(x, xs, ys):
    """Piecewise-linear interpolation of ys (numbers or lists) at x, clamped at the ends."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            t = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            a, b = ys[i - 1], ys[i]
            return [p + (q - p) * t for p, q in zip(a, b)] if isinstance(a, list) else a + (b - a) * t


def sample_grid(table, nx, ny, u, v):
    """Bilinear sample of a cell-centred nx*ny table at normalised (u, v) in [0, 1]."""
    x = min(max(u * nx - 0.5, 0), nx - 1)
    y = min(max(v * ny - 0.5, 0), ny - 1)
    x0, y0 = min(int(x), nx - 2), min(int(y), ny - 2)
    fx, fy = x - x0, y - y0
    at = lambda i, j: table[j * nx + i]
    return ((at(x0, y0) * (1 - fx) + at(x0 + 1, y0) * fx) * (1 - fy)
            + (at(x0, y0 + 1) * (1 - fx) + at(x0 + 1, y0 + 1) * fx) * fy)


def sect_sizes(length):
    """8 sector sizes covering half the image (the ISP mirrors them), as even as integers allow."""
    half = length // 2
    sizes = [half // 8] * 8
    for i in range(half - sum(sizes)):
        sizes[2 * i % 8 + i // 4 % 2] += 1
    return sizes


def vertices(length):
    s = sect_sizes(length)
    edges = [0]
    for size in s + s[::-1]:
        edges.append(edges[-1] + size)
    return edges  # 17 positions, 0 .. 2*sum(s)


def lsc_tables(alsc, ct, mode, crop, strength):
    """R, Gr, Gb, B 17x17 tables (1024 = 1.0) for one CT, mode and vignetting strength."""
    w, h = map(int, mode.split("x"))
    cl, ctop, cw, ch = crop
    cts = [c["ct"] for c in alsc["calibrations_Cr"]]
    cr = interp(ct, cts, [c["table"] for c in alsc["calibrations_Cr"]])
    cb = interp(ct, cts, [c["table"] for c in alsc["calibrations_Cb"]])
    lum = alsc["luminance_lut"]
    nx, ny = 16, 12
    r, g, b = [], [], []
    xs, ys = vertices(w), vertices(h)
    for y in ys:
        for x in xs:
            u = (cl + x / w * cw) / SENSOR_W
            v = (ctop + y / h * ch) / SENSOR_H
            l = 1 + (sample_grid(lum, nx, ny, u, v) - 1) * strength / 100
            g.append(l)
            r.append(l * sample_grid(cr, nx, ny, u, v))
            b.append(l * sample_grid(cb, nx, ny, u, v))

    def norm(t):  # rkaiq convention: each channel's smallest gain is 1.0
        m = min(t)
        out = [round(1024 * a / m) for a in t]
        if max(out) > LSC_MAX:
            print(f"warning: {mode} LSC gain {max(out) / 1024:.2f} clipped", file=sys.stderr)
        return [min(a, LSC_MAX) for a in out]

    def orient(t):  # rows top to bottom, 17 per row, in readout order
        rows = [t[i:i + 17] for i in range(0, 289, 17)]
        flip = CIS_FLIP ^ (3 if ROTATE_180 else 0)
        if flip & 1:
            rows = [row[::-1] for row in rows]
        if flip & 2:
            rows = rows[::-1]
        return [v for row in rows for v in row]

    g = orient(norm(g))
    return orient(norm(r)), g, list(g), orient(norm(b))


def desaturate(m, sat):
    """Blend a row-major 3x3 CCM toward its luminance output, keeping grey neutral."""
    luma = [0.299, 0.587, 0.114]
    y = [sum(luma[i] * m[i * 3 + j] for i in range(3)) for j in range(3)]
    return [round(m[i] * sat + y[i % 3] * (1 - sat), 4) for i in range(9)]


def headroom_gamma(curve, scale, knee):
    """The gamma curve applied to x / scale, with a shoulder from knee (of full scale) instead of a clip."""
    top = 4095
    x0 = knee * top * scale  # input where x / scale reaches the knee
    room = top - x0 / scale
    out = []
    for x in GAMMA_X:
        if x <= x0:
            y = x / scale
        else:  # slope 1/scale at x0, approaching full scale
            y = x0 / scale + room * (1 - math.exp(-(x - x0) / scale / room))
        out.append(round(interp(min(y, top), GAMMA_X, curve)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tuning", default=TUNING_URL, help="libcamera tuning JSON (path or URL)")
    ap.add_argument("--template", default=TEMPLATE_URL, help="rkaiq ISP21 IQ JSON (path or URL)")
    ap.add_argument("-o", "--output", default=os.path.join(HERE, "..", "iq", "imx708_arducam-b0310_m12-120.json"))
    args = ap.parse_args()

    pi = {next(iter(a)): next(iter(a.values())) for a in fetch(args.tuning, "tuning.json")["algorithms"]}
    iq = fetch(args.template, "template.json")
    s = iq["main_scene"][0]["sub_scene"][0]["scene_isp21"]

    # --- sensor ---------------------------------------------------------------------------
    sc = iq["sensor_calib"]
    sc["resolution"] = {"width": 2304, "height": 1296}
    # reg = C1 * gain^M0 - C0: the driver takes analogue gain x1024 (1x .. 16x).
    sc["Gain2Reg"].update({"GainMode": "EXPGAIN_MODE_LINEAR",
                           "GainRange": [1, 16, 1024, 0, 1, 1024, 16384], "GainRange_len": 7})
    gs = sc["CISGainSet"]
    gs["CISAgainRange"] = {"Min": 1, "Max": 16}
    gs["CISDgainRange"] = {"Min": 1, "Max": 1}  # sensor digital gain unused; ISP gain instead
    lin = sc["CISTimeSet"]["Linear"]
    lin["CISTimeRegMin"] = 4
    lin["CISLinTimeRegMaxFac"]["fCoeff"] = [1, 48]  # exposure <= frame length - 48 lines
    lin["CISTimeRegOdevity"]["fCoeff"] = [2, 0]  # binned modes step exposure by 2 lines
    sc["CISHdrSet"]["hdr_en"] = 0
    sc["CISMinFps"] = 10
    sc["CISFlip"] = CIS_FLIP
    iq["module_calib"]["sensor_module"].update({"FNumber": 2.0, "EFL": 2.7})

    # --- exposure: fixed 30 fps (0 would let rkaiq run the sensor flat out, 56 fps) -----------
    comm = s["ae_calib"]["CommCtrl"]
    comm["AecFrameRateMode"] = {"isFpsFix": 1, "FpsValue": FPS}
    comm["AecAntiFlicker"]["Frequency"] = "AECV2_FLICKER_FREQUENCY_50HZ"  # UK mains, indoors

    # --- black level: libcamera gives it in 16 bits, rkaiq's ISP21 BLC works in 12 bits --------
    black = pi["rpi.black_level"]["black_level"] / 16
    blc = s["ablc_calib"]["BlcTuningPara"]["BLC_Data"]
    for ch in ("R_Channel", "Gr_Channel", "Gb_Channel", "B_Channel"):
        blc[ch] = [black] * len(blc["ISO"])

    # --- white balance gains per illuminant, from the CT curve (ct, R/G, B/G) -----------------
    curve = pi["rpi.awb"]["ct_curve"]
    cts, rs, bs = curve[0::3], curve[1::3], curve[2::3]
    gains = {}
    for name, ct in ILLUMINANT_CT.items():
        r, b = interp(ct, cts, rs), interp(ct, cts, bs)
        gains[name] = [round(1 / r, 4), 1, 1, round(1 / b, 4)]
    for ls in s["wb_v21"]["autoPara"]["lightSources"]:
        if ls["name"] in gains:
            ls["standardGainValue"] = gains[ls["name"]]
    # Daylight only, with this sensor's gains for the fallbacks: the first frames and too few white
    # points (night) start from D50, the day fallbacks are D50 (dim) to D65 (bright).
    for ls in s["wb_v21"]["autoPara"]["lightSources"]:
        if ls["name"] not in AWB_LIGHTS:
            ls["staWeight"] = [0] * len(ls["staWeight"])
        ls["defaultDayGainLow"], ls["defaultDayGainHigh"] = gains["D50"], gains["D65"]
    ext = s["wb_v21"]["autoExtPara"]
    ext["lightSourceForFirstFrame"] = "D50"
    ext["defaultNightGain"] = gains["D50"]
    ext["dampFactor"].update(AWB_DAMP)
    ext["wbGainDaylightClip"]["enable"] = 1
    # Fixed daylight gains for manual mode (CALIB_WB_MODE_MANUAL), if auto misbehaves.
    s["wb_v21"]["manualPara"]["mode"] = "CALIB_MWB_MODE_WBGAIN"
    s["wb_v21"]["manualPara"]["cfg"]["mwbGain"] = gains["D50"]

    # --- colour matrices -------------------------------------------------------------------
    ccms = pi["rpi.ccm"]["ccms"]
    ccm_cts = [c["ct"] for c in ccms]
    tp = s["ccm_calib"]["TuningPara"]
    for m in tp["matrixAll"]:
        if m["illumination"] in ILLUMINANT_CT:
            full = interp(ILLUMINANT_CT[m["illumination"]], ccm_cts, [c["ccm"] for c in ccms])
            m["ccMatrix"] = desaturate(full, m["saturation"] / 100)
            m["ccOffsets"] = [0, 0, 0]
    for c in tp["aCcmCof"]:
        if c["name"] in gains:
            c["awbGain"] = [gains[c["name"]][0], gains[c["name"]][3]]

    # --- lens shading ----------------------------------------------------------------------
    alsc = pi["rpi.alsc"]
    lsc = s["lsc_v2"]
    lsc["common"]["resolutionAll"] = [
        {"name": mode, "lsc_sect_size_x": sect_sizes(int(mode.split("x")[0])),
         "lsc_sect_size_y": sect_sizes(int(mode.split("x")[1]))} for mode in MODES]
    lsc["common"]["resolutionAll_len"] = len(MODES)
    ills = [i for i in lsc["alscCoef"]["illAll"] if i["name"] in ILLUMINANT_CT or i["name"] == "GRAY"]
    tables = []
    for ill in ills:
        ct = ILLUMINANT_CT.get(ill["name"], 5000)  # GRAY: low-light fallback, neutral-ish
        ill["tableUsed"] = [{"name": f"{ill['name']}_{v}"} for v in VIG_TABLES]
        ill["tableUsed_len"] = len(VIG_TABLES)
        if ill["name"] != "GRAY":
            ill.update(VIG_BY_GAIN)
            ill["wbGain"] = [gains[ill["name"]][0], gains[ill["name"]][3]]
        for mode, crop in MODES.items():
            for vig in VIG_TABLES:
                r, gr, gb, b = lsc_tables(alsc, ct, mode, crop, vig)
                tables.append({"name": f"{mode}_{ill['name']}_{vig}", "resolution": mode,
                               "illumination": ill["name"], "vignetting": vig,
                               "lsc_samples_red": {"uCoeff": r}, "lsc_samples_greenR": {"uCoeff": gr},
                               "lsc_samples_greenB": {"uCoeff": gb}, "lsc_samples_blue": {"uCoeff": b}})
    lsc["alscCoef"]["illAll"] = ills
    lsc["alscCoef"]["illAll_len"] = len(ills)
    lsc["tbl"]["tableAll"] = tables
    lsc["tbl"]["tableAll_len"] = len(tables)

    # --- HDR scene: the normal one with the AE and colour changes above ------------------------
    h = copy.deepcopy(s)
    dy = h["ae_calib"]["LinearAeCtrl"]["DySetpoint"]
    dy["DySetpoint"] = [round(v * HDR_SETPOINT_SCALE, 1) for v in dy["DySetpoint"]]
    h["cproc"]["param"]["saturation"] = HDR_SATURATION
    h["wb_v21"]["autoExtPara"]["wbGainOffset"] = {"enable": 1, "offset": HDR_AWB_OFFSET}
    for t in h["lsc_v2"]["tbl"]["tableAll"]:
        for ch in ("lsc_samples_red", "lsc_samples_greenR", "lsc_samples_greenB", "lsc_samples_blue"):
            t[ch]["uCoeff"] = [round(v * HDR_LSC_SCALE) for v in t[ch]["uCoeff"]]
    gp = h["agamma_calib_v10"]["GammaTuningPara"]
    assert gp["Gamma_out_segnum"] == "GAMMATYPE_LOG" and len(gp["Gamma_curve"]) == len(GAMMA_X)
    gp["Gamma_curve"] = headroom_gamma(gp["Gamma_curve"], HDR_LSC_SCALE, HDR_KNEE)
    iq["main_scene"] = [iq["main_scene"][0],
                        {"name": "hdr", "sub_scene": [{"name": "day", "scene_isp21": h}], "sub_scene_len": 1}]
    iq["main_scene_len"] = len(iq["main_scene"])

    out = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump(iq, f, indent=1)
        f.write("\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
