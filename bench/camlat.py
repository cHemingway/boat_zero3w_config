#!/usr/bin/python3
# Board-side camera latency, per stage, for the live IMX708 stream: from the ISP's frame
# timestamp (start of the frame's readout from the sensor) to the last RTP packet of that frame
# leaving for the network. Needs python3-gi and the camera stack from pyinfra/camera.py.
# Usage: LD_PRELOAD=/usr/local/lib/v4l2-contig.so camlat.py HOST [SECONDS]
import sys, gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib

host = sys.argv[1]
seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 15
Gst.init(None)
p = Gst.parse_launch(
    "v4l2src name=src device=/dev/video1 io-mode=dmabuf "
    "! video/x-raw,format=NV12,width=1280,height=720,framerate=30/1 "
    "! queue max-size-buffers=4 ! mpph264enc name=enc bps=4000000 rc-mode=cbr gop=30 "
    "! h264parse config-interval=-1 ! rtph264pay mtu=1400 pt=96 config-interval=-1 "
    f"! udpsink name=sink host={host} port=5600 sync=false "
    # rkaiq only runs 3A (exposure, white balance) while the main path streams.
    "v4l2src name=main device=/dev/video0 ! video/x-raw,format=NV12,width=2304,height=1296 ! fakesink sync=false")
# rkisp_selfpath's node can move between boots: look it up rather than trusting /dev/video1.
import subprocess
self_path = subprocess.run(["media-ctl", "-d", "/dev/media0", "-e", "rkisp_selfpath"],
                           capture_output=True, text=True, check=True).stdout.strip()
p.get_by_name("src").set_property("device", self_path)
p.get_by_name("main").set_property("device", subprocess.run(
    ["media-ctl", "-d", "/dev/media0", "-e", "rkisp_mainpath"], capture_output=True, text=True, check=True).stdout.strip())

clock = Gst.SystemClock.obtain()  # the pipeline's clock: CLOCK_MONOTONIC, like V4L2 timestamps
frames = {}  # pts -> {stage: time}
encoded = []  # pts of frames out of the encoder, in order, until their last RTP packet is sent

def stamp(stage, last=False):
    def probe(pad, info):
        buf = info.get_buffer()
        f = frames.setdefault(buf.pts, {})
        if last or stage not in f:
            f[stage] = clock.get_time()
        return Gst.PadProbeReturn.OK
    return probe

p.get_by_name("src").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, stamp("dequeued"))
p.get_by_name("enc").get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, stamp("enc_in"))
def enc_out(pad, info):
    stamp("enc_out")(pad, info)
    encoded.append(info.get_buffer().pts)
    return Gst.PadProbeReturn.OK

def sent(pad, info):
    # The payloader retimes packets, so match frames by order: the RTP marker bit is set on the
    # last packet of each frame.
    # rtph264pay pushes a frame's packets as one buffer list when it can.
    if info.type & Gst.PadProbeType.BUFFER_LIST:
        lst = info.get_buffer_list()
        bufs = [lst.get(i) for i in range(lst.length())]
    else:
        bufs = [info.get_buffer()]
    for buf in bufs:
        if buf.extract_dup(1, 1)[0] & 0x80 and encoded:  # RTP header: marker bit
            frames[encoded.pop(0)]["sent"] = clock.get_time()
    return Gst.PadProbeReturn.OK

p.get_by_name("enc").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, enc_out)
p.get_by_name("sink").get_static_pad("sink").add_probe(
    Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST, sent)

loop = GLib.MainLoop()
bus = p.get_bus(); bus.add_signal_watch()
bus.connect("message::eos", lambda *a: loop.quit())
bus.connect("message::error", lambda b, m: (print(m.parse_error()), loop.quit()))
GLib.timeout_add_seconds(seconds, lambda: p.send_event(Gst.Event.new_eos()) and False)
p.set_state(Gst.State.PLAYING); loop.run()
base = p.get_base_time()
p.set_state(Gst.State.NULL)

stages = [("ISP to app", "captured", "dequeued"), ("queue", "dequeued", "enc_in"),
          ("encode", "enc_in", "enc_out"), ("parse/payload/send", "enc_out", "sent"),
          ("total", "captured", "sent")]
rows = {name: [] for name, _, _ in stages}
for pts, f in sorted(frames.items())[30:]:  # skip the first second
    f["captured"] = pts + base  # v4l2src maps the driver's monotonic timestamp to running time
    for name, a, b in stages:
        if a in f and b in f:
            rows[name].append((f[b] - f[a]) / 1e6)
for name, v in rows.items():
    v.sort(); n = len(v)
    if n:
        print(f"{name:20s} n={n:4d}  p50 {v[n // 2]:6.1f} ms  p95 {v[int(n * .95)]:6.1f}  max {v[-1]:6.1f}")
