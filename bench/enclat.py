#!/usr/bin/python3
# Per-frame encoder latency (frame in on the sink pad -> packet out on the src pad),
# with frames paced at the clip's real frame rate, like a camera. Usage: enclat.py ENC W H FPS
import sys, time, gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib
enc, w, h, fps = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
Gst.init(None)
scale = "" if w == 1920 else f"width={w} height={h}"
p = Gst.parse_launch(
    f"filesrc location=src1080p{fps}.mp4 ! qtdemux ! h264parse ! mppvideodec ! identity sync=true ! "
    f"queue max-size-buffers=2 ! {enc} name=enc {scale} bps=4000000 rc-mode=cbr gop={fps} ! fakesink sync=false")
e = p.get_by_name("enc"); t_in, lat = {}, []
def on_in(pad, info):
    t_in[info.get_buffer().pts] = time.monotonic(); return Gst.PadProbeReturn.OK
def on_out(pad, info):
    t = t_in.pop(info.get_buffer().pts, None)
    if t is not None: lat.append((time.monotonic() - t) * 1000)
    return Gst.PadProbeReturn.OK
e.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, on_in)
e.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, on_out)
loop = GLib.MainLoop()
bus = p.get_bus(); bus.add_signal_watch()
bus.connect("message::eos", lambda *a: loop.quit())
bus.connect("message::error", lambda b, m: (print(m.parse_error()), loop.quit()))
GLib.timeout_add_seconds(12, lambda: p.send_event(Gst.Event.new_eos()) and False)
p.set_state(Gst.State.PLAYING); loop.run(); p.set_state(Gst.State.NULL)
lat = sorted(lat[fps:])  # skip the first second (encoder start-up)
n = len(lat)
print(f"{enc} {w}x{h}@{fps}: frames {n}  avg {sum(lat)/n:5.1f} ms  p50 {lat[n//2]:5.1f}  "
      f"p95 {lat[int(n*.95)]:5.1f}  max {lat[-1]:5.1f}  (frame interval {1000/fps:.1f} ms)")
