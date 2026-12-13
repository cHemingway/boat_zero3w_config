# Performance

Encoder load, live camera load and latency on the RK3566. [video-path.md](video-path.md) has where
the data is copied and the DDR bandwidth.

## Encoder benchmarks

[bench/](../bench/) holds the scripts used to check that the RK3566 can stream to WFB-NG and record at
the same time: copy them and the clips from `make-clips.sh` to `~/bench` on the board, then run
`matrix.sh` (load) or `enclat.py` (per-frame encoder latency, needs `python3-gi`). Stop the
`wfb-camera` service first. Source is a decoded 1080p clip; WFB branch is 720p H.264 at 4 Mbit/s CBR
into WFB-NG.

| WFB stream | Recording | Wall time (30 s clip) | RKVENC util | CPU | Result |
|---|---|---|---|---|---|
| 720p30 | none | 30.2 s | 15% | 15% | 0 dropped |
| 720p30 | 1080p30 H.265, 20 Mbit/s | 30.2 s | 50% | 24% | 0 dropped, all frames recorded |
| 720p30 | 1080p30 H.264, 25 Mbit/s | 30.3 s | 50% | 25% | 0 dropped, all frames recorded |
| 720p60 | 1080p30 H.265, 20 Mbit/s | 30.3 s | 63% | – | keeps up |
| 720p30 | 1080p60 H.265, 20 Mbit/s | 30.3 s | 81% | – | keeps up |
| 720p60 | 1080p60 H.265 or H.264 | 34.5–36 s | 82% | – | can't keep up |
| 720p30 | 2304x1296p30 H.265, 20 Mbit/s | 30.3 s | 68% | 24% | 0 dropped, all frames recorded |
| 720p30 | 2304x1296p30 H.264 L5.1, 25 Mbit/s | 30.4 s | 64% | 22% | 0 dropped, all frames recorded |

Encoder latency is about 14–16 ms median for both H.264 and H.265 (under one frame). At 4 Mbit/s
1080p, `mpph264enc` matches x264 ultrafast (39.7 dB PSNR) and `mpph265enc` is about 2 dB better.
The second encoder (VEPU2) is JPEG-only in practice on the RK3566, so both streams share RKVENC.

The 2304x1296 rows (`matrix-1296.sh`, clip from `make-clips.sh`) are the IMX708's full binned frame.
Run flat out, that pair takes about 24 s for 30 s of video, so the encoder tops out near 37 fps at
this size. 30 fps leaves headroom. H.264 at this size needs level 5.1.

## Live camera

`wfb-camera` streaming and recording, 30 s run: 912 frames recorded (30.0 fps), RKVENC 61% average
(66% peak), CPU 16%, 55 °C peak, 0 WFB packets dropped.

## Latency

720p30 H.264, 4 Mbit/s, to a Mac over home WiFi, ffmpeg decoding. Measured with the camera filming a
millisecond clock on the Mac's screen, plus per-stage probes:

| Stage | Median | Measured with |
|---|---|---|
| Clock on screen → ISP frame-start timestamp | 79 ms | `bench/camstamp.py`: frames stamped with capture wall time, board/Mac clock offset measured to ±2 ms |
| ISP frame start → frame in the app | 18 ms | `bench/camlat.py` (mostly the 17 ms sensor readout) |
| Queue + H.264 encode + packetise + send | 9 ms | `bench/camlat.py` |
| WiFi | ~2 ms | ping |
| Mac: last packet in → decoded frame | 40 ms | relay script, keyframe-aligned |

Filming the screen end to end gave about 190–210 ms. The board's share, from readout start to the
packet leaving, is 27 ms. Most of the first row is probably the Mac and browser taking time to show
the clock, which a real scene doesn't have, so true glass-to-glass should be nearer 100 ms plus the
viewer's display delay. That's an inference: the display delay wasn't measured on its own. Those
end-to-end runs also had exposure stuck at 30 ms (rkaiq only runs 3A while the main path streams; see
[architecture.md](architecture.md#recording-and-streaming)).

HDR doesn't change the board's share. Back-to-back 30 s runs of `bench/camlat.py`, median (p95):
HDR 27.2 ms (35.9), linear 26.8 ms (35.7). ISP to app was 18.4 ms against 18.3 ms; the encode and
send stages were the same.
