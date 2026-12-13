#!/usr/bin/python3
# Save camera frames named with their capture time as wall-clock seconds.milliseconds (from the
# ISP's frame-start timestamp), for checking against a millisecond clock filmed by the camera.
# Usage: LD_PRELOAD=/usr/local/lib/v4l2-contig.so camstamp.py OUTDIR [COUNT] [EVERY]
import subprocess, sys, time, gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib
out, count, every = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 12, \
    int(sys.argv[3]) if len(sys.argv) > 3 else 15
node = lambda name: subprocess.run(["media-ctl", "-d", "/dev/media0", "-e", name],
                                  capture_output=True, text=True, check=True).stdout.strip()
dev, main = node("rkisp_selfpath"), node("rkisp_mainpath")
Gst.init(None)
p = Gst.parse_launch(f"v4l2src device={dev} io-mode=mmap "
    "! video/x-raw,format=NV12,width=1280,height=720,framerate=30/1 ! appsink name=s emit-signals=true sync=false "
    # rkaiq only runs 3A (exposure, white balance) while the main path streams.
    f"v4l2src device={main} ! video/x-raw,format=NV12,width=2304,height=1296 ! fakesink sync=false")
mono_to_real = time.time() - time.monotonic()
n, saved = 0, 0
loop = GLib.MainLoop()
def on_sample(sink):
    global n, saved
    s = sink.emit("pull-sample"); buf = s.get_buffer(); n += 1
    if n > 60 and n % every == 0:
        real = (buf.pts + p.get_base_time()) / 1e9 + mono_to_real
        ok, m = buf.map(Gst.MapFlags.READ)
        with open(f"{out}/f{saved:02d}_{time.strftime('%S', time.localtime(real))}.{int(real * 1000) % 1000:03d}.nv12", "wb") as f:
            f.write(m.data)
        buf.unmap(m); saved += 1
        if saved >= count: GLib.idle_add(loop.quit)
    return Gst.FlowReturn.OK
p.get_by_name("s").connect("new-sample", on_sample)
p.set_state(Gst.State.PLAYING); loop.run(); p.set_state(Gst.State.NULL)
