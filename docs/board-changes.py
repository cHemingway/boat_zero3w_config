#!/usr/bin/env python3
"""Generate board-changes.svg: what this repo adds on top of stock Armbian.
Rows: where it sits on the board. Columns: what it's for. Colour: which script installs it.
Arrows: what runs, loads or reads what. Boxes in a cell are stacked in the order given, so a box that
runs another sits at the edge of its cell nearest the other, keeping the arrow short.

Edit ROWS and LINKS when a deploy changes, then run: docs/board-changes.py
"""
from html import escape
from pathlib import Path

# Colour classes reuse video-path.svg's palette.
IMG, SETUP, WFB, CAM = "h", "k", "u", "r"

COLS = ["Base system", "Radio link", "Video encoding", "Camera"]
# Top to bottom: userspace at the top, boot at the bottom, as in video-path.svg. Services sit
# above the scripts they run, and scripts above the packages they run.
# Each box: (id, colour, title, detail lines). Add " opt" to the colour for something that's
# off by default (drawn dashed).
ROWS = [
    ("Services", "systemd", [
        [],
        [("svc_wfb", WFB, "wifibroadcast@drone", ["radio; video in on UDP 5602"])],
        [],
        [("svc_aiq", CAM, "rkaiq_3A.service", ["ISP 3A from boot"]),
         ("svc_cam", CAM, "wfb-camera.service", ["camera from boot"])],
    ]),
    ("Scripts", "/usr/local", [
        [],
        [],
        [("contig", CAM, "v4l2-contig.so", ["LD_PRELOAD: NV12, no copy"]),
         ("testvid", WFB, "wfb-test-video", ["test pattern → UDP 5602"])],
        [("cam", CAM, "wfb-camera", ["720p H.264 → UDP 5602", "2304x1296 H.265 → SD"]),
         ("hdr", CAM, "camera-hdr", ["HDR on/off, by hand"]),
         ("rebind", CAM, "camera-rebind", ["relinks ISP to the sensor"]),
         ("aiqstart", CAM, "rkaiq-3a-start", ["picks the IQ scene"])],
    ]),
    ("Packages", "apt, .deb", [
        [("pkgs", SETUP, "Packages", ["apt full-upgrade, btop", "no avahi (resolved does mDNS)"])],
        [("wfbng", WFB, "wfb-ng", ["apt.wfb-ng.org"])],
        [("jelly", WFB, "jellyfin-ffmpeg8", ["ffmpeg with h264_rkmpp"]),
         ("mpp", WFB, "MPP + GStreamer", ["librockchip-mpp1, librga2", "gstreamer1.0-rockchip1",
                                          "built by rockchip-gst/"])],
        [("rkaiq", CAM, "camera-engine-rkaiq", ["rkaiq_3A_server", "built by rkaiq/"])],
    ]),
    ("Config", "/etc", [
        [("preset", IMG, "First-login preset", ["user, SSH key, hostname"]),
         ("wifi", IMG, "WiFi", ["netplan, wlan0"]),
         ("mdns", SETUP, "mDNS in resolved", ["resolved.conf.d/mdns.conf"]),
         ("sudo", SETUP, "Passwordless sudo", ["sudoers.d/90-<user>-nopasswd"])],
        [("wfbcfg", WFB, "wifibroadcast.cfg", ["ch 165, GB, drone profile"]),
         ("dronekey", WFB, "drone.key", ["pairs with the GS's gs.key"])],
        [("mppudev", WFB, "Encoder device access", ["udev: mpp, rga, dma_heap"])],
        [("iq", CAM, "IQ file", ["iqfiles/imx708_…json"]),
         ("rule", CAM, "udev rebind rule", ["on imx708 bind"])],
    ]),
    ("Kernel", "modules, sysctl", [
        [("dkmsjobs", SETUP, "DKMS: 2 build jobs", ["framework.conf.d"])],
        [("rtl", WFB, "88XXau_wfb (DKMS)", ["svpcom v5.2.20, 2-job build", "in-tree 88XXau blacklisted"]),
         ("bpf", WFB, "BPF JIT on", ["sysctl.d/90-wfb-ng.conf"])],
        [],
        [("imx708", CAM, "imx708_boat (DKMS)", ["native 2304x1296, 180°", "HDR at boot: modprobe.d"])],
    ]),
    ("Boot", "/boot", [
        [("env", IMG, "armbianEnv.txt", ["serialcon=ttyFIQ0"]),
         ("fixup", IMG + " opt", "fixup.scr", ["SD at 50 MHz", "only with SD_SAFE_MODE=1"])],
        [], [],
        [("overlay", CAM, "Camera overlay", ["overlay-user/…imx708.dtbo", "user_overlays= in armbianEnv"])],
    ]),
]

# (from, to, kind, route). kind: "run", "load" or "read". route:
#   "down"     straight down, from the bottom of one box to the top of the box below it
#   "across"   straight across, level with the middle of the target
#   ("L"|"R", offset[, exit])  out of the side of the source, along the gutter on that side of
#              its column (offset px from the column edge), then into the target's facing side.
#              exit: where on the source's side to leave, as a fraction of its height.
LINKS = [
    ("svc_wfb", "wfbng", "run", "down"),
    ("svc_cam", "cam", "run", "down"),
    ("svc_aiq", "aiqstart", "run", ("R", 16)),
    ("aiqstart", "rkaiq", "run", "down"),
    ("rule", "rebind", "run", ("L", 14)),
    ("cam", "contig", "load", "across"),
    ("cam", "mpp", "run", ("L", 28, 0.8)),
    ("testvid", "jelly", "run", "down"),
    ("rkaiq", "iq", "read", "down"),
    ("wfbng", "wfbcfg", "read", "down"),
    ("wfbng", "dronekey", "read", ("R", 16, 0.7)),
]

LEGEND = [(IMG, "prepare_image.py (in the image)"), (SETUP, "setup.py"), (WFB, "wfb_ng.py"), (CAM, "camera.py")]

M, LBLW, COLW, GAP, RGUT = 20, 108, 200, 44, 34
W = M * 2 + LBLW + 4 * COLW + 3 * GAP + RGUT
X0 = M + LBLW
BOX_GAP, PAD = 8, 12


def box_h(lines):
    return 26 + 15 * len(lines)


def col_x(i):
    return X0 + i * (COLW + GAP)


out, boxes = [], {}
y = 20
for i, name in enumerate(COLS):
    out.append(f'<text class="th c hdr" x="{col_x(i) + COLW / 2:.0f}" y="{y + 10}">{escape(name)}</text>')
y += 32

for label, sub, cells in ROWS:
    heights = [sum(box_h(b[3]) for b in c) + BOX_GAP * max(len(c) - 1, 0) for c in cells]
    rh = max(heights) + 2 * PAD
    out.append(f'<rect class="band" x="{M}" y="{y}" width="{W - 2 * M}" height="{rh}" rx="12"/>')
    out.append(f'<text class="ts lbl b" x="{M + 12}" y="{y + 16}">{escape(label)}</text>')
    out.append(f'<text class="tx lbl" x="{M + 12}" y="{y + 32}">{escape(sub)}</text>')
    for i, cell in enumerate(cells):
        bx, by = col_x(i), y + PAD
        for bid, cls, title, lines in cell:
            h = box_h(lines)
            cx = bx + COLW / 2
            boxes[bid] = (bx, by, h, i)
            parts = [f'<rect class="box" x="{bx}" y="{by}" width="{COLW}" height="{h}" rx="8"/>',
                     f'<text class="th" x="{cx:.0f}" y="{by + 15}">{escape(title)}</text>']
            for j, ln in enumerate(lines):
                parts.append(f'<text class="ts c" x="{cx:.0f}" y="{by + 32 + 15 * j}">{escape(ln)}</text>')
            out.append(f'<g class="{cls}">' + "".join(parts) + "</g>")
            by += h + BOX_GAP
    y += rh + 10

# Links, drawn over the bands but checked by hand not to cross any box.
for src, dst, kind, route in LINKS:
    sx, sy, sh, sc = boxes[src]
    dx, dy, dh, dc = boxes[dst]
    if route == "down":
        x = sx + COLW / 2
        pts = [(x, sy + sh), (x, dy)]
    elif route == "across":
        ym = dy + dh / 2
        pts = [(sx, ym), (dx + COLW, ym)] if dc < sc else [(sx + COLW, ym), (dx, ym)]
    else:
        side, off, *ex = route
        ys = sy + sh * (ex[0] if ex else 0.5)
        ym = dy + dh / 2
        gx = sx - off if side == "L" else sx + COLW + off
        x0 = sx if side == "L" else sx + COLW
        x1 = dx + COLW if dx + COLW <= gx else dx
        if dx < gx < dx + COLW:  # same column: enter on the gutter's side
            x1 = dx if side == "L" else dx + COLW
        pts = [(x0, ys), (gx, ys), (gx, ym), (x1, ym)]
    d = "M" + " L".join(f"{px:.0f} {py:.0f}" for px, py in pts)
    out.append(f'<path class="arr {kind}" d="{d}" marker-end="url(#a-{kind})"/>')

# Legend
y += 6
lx = X0
out.append(f'<text class="ts lbl" x="{M + 12}" y="{y + 8}">Installed by</text>')
for cls, name in LEGEND:
    out.append(f'<g class="{cls}"><rect class="box" x="{lx}" y="{y}" width="16" height="16" rx="4"/></g>'
               f'<text class="ts lbl" x="{lx + 22}" y="{y + 8}">{escape(name)}</text>')
    lx += 22 + round(6.1 * len(name)) + 28
y += 26
lx = X0
out.append(f'<text class="ts lbl" x="{M + 12}" y="{y + 8}">Arrows</text>')
for kind, name in [("run", "runs"), ("load", "loads (LD_PRELOAD)"), ("read", "reads")]:
    out.append(f'<path class="arr {kind}" d="M{lx} {y + 8} L{lx + 30} {y + 8}" marker-end="url(#a-{kind})"/>'
               f'<text class="ts lbl" x="{lx + 40}" y="{y + 8}">{escape(name)}</text>')
    lx += 40 + round(6.1 * len(name)) + 32
out.append(f'<g class="h opt"><rect class="box" x="{lx}" y="{y}" width="16" height="16" rx="4"/></g>'
           f'<text class="ts lbl" x="{lx + 22}" y="{y + 8}">dashed: off by default</text>')
H = y + 16 + 20

STYLE = """<style>
text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;dominant-baseline:central}
.th{font-size:13px;font-weight:500;text-anchor:middle}.ts{font-size:11.5px}.tx{font-size:10.5px}.c{text-anchor:middle}.b{font-weight:600}
.hdr{fill:#444441}
.band{fill:none;stroke:#B4B2A9;stroke-width:.5;stroke-dasharray:4 4}.lbl{fill:#5F5E5A}
.arr{fill:none;stroke-width:1.5;stroke:#5F5E5A}.load{stroke-dasharray:4 3}.read{stroke-width:1.2;stroke-dasharray:1 3;stroke-linecap:round}.m{fill:#5F5E5A}
rect.box{stroke-width:.5}.opt rect.box{stroke-width:1;stroke-dasharray:4 3}
.u rect{fill:#EEEDFE;stroke:#534AB7}.u .th{fill:#3C3489}.u .ts{fill:#534AB7}
.k rect{fill:#E1F5EE;stroke:#0F6E56}.k .th{fill:#085041}.k .ts{fill:#0F6E56}
.r rect{fill:#FAEEDA;stroke:#854F0B}.r .th{fill:#633806}.r .ts{fill:#854F0B}
.h rect{fill:#F1EFE8;stroke:#5F5E5A}.h .th{fill:#444441}.h .ts{fill:#5F5E5A}
@media (prefers-color-scheme:dark){
.hdr{fill:#F1EFE8}.band{stroke:#5F5E5A}.lbl{fill:#B4B2A9}.arr{stroke:#D3D1C7}.m{fill:#D3D1C7}
.u rect{fill:#3C3489;stroke:#AFA9EC}.u .th{fill:#EEEDFE}.u .ts{fill:#CECBF6}
.k rect{fill:#085041;stroke:#5DCAA5}.k .th{fill:#E1F5EE}.k .ts{fill:#9FE1CB}
.r rect{fill:#633806;stroke:#EF9F27}.r .th{fill:#FAEEDA}.r .ts{fill:#FAC775}
.h rect{fill:#444441;stroke:#B4B2A9}.h .th{fill:#F1EFE8}.h .ts{fill:#D3D1C7}}
</style>"""
DEFS = ("<defs>" + "".join(
    f'<marker id="a-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
    f'orient="auto-start-reverse"><path class="m" d="M0 1 L9 5 L0 9 z"/></marker>' for k in ("run", "load", "read"))
    + "</defs>")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="t d">\n'
       '<title id="t">What this repo changes on top of stock Armbian</title>\n'
       '<desc id="d">Grid of the files, packages, drivers, services and scripts the image preparation and the '
       'pyinfra deploys add to the board. Rows are where each sits (systemd, /usr/local, packages, /etc, '
       'kernel, boot); columns are what it is for (base system, radio link, video encoding, camera); colour is '
       'which script installs it. Arrows show which service or rule runs which script or package: '
       'wifibroadcast@drone runs wfb-ng, wfb-camera.service runs wfb-camera, which runs the MPP GStreamer '
       'plugins and preloads v4l2-contig.so, rkaiq_3A.service runs rkaiq-3a-start, which runs '
       'camera-engine-rkaiq, the udev rebind rule runs camera-rebind, and wfb-test-video runs '
       'jellyfin-ffmpeg8. Dotted arrows show reads: rkaiq reads the IQ file, and wfb-ng reads '
       'wifibroadcast.cfg and drone.key.</desc>\n'
       + STYLE + "\n" + DEFS + "\n" + "\n".join(out) + "\n</svg>\n")
(Path(__file__).with_suffix(".svg")).write_text(svg)
