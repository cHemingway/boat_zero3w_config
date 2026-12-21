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

## Radio TX power

The RTL8812AU takes its power through the board and drops off USB if it transmits at too high a power,
taking WFB-NG down with it. TX power is set as `TX_POWER_IDX` in
[wfb_ng.py](../pyinfra/wfb_ng.py), now 40; [bench/tx-power-test.sh](../bench/tx-power-test.sh)
tests levels. Each index step is roughly 0.5 dB. Results, December 2026, indoors, with WFB-NG and the
camera stream running:

| Connection | Index | Result |
|---|---|---|
| Through a USB hub | default (full) | dropped after 15–30 s |
| First direct cable | default (full) | dropped after about 70 s |
| First direct cable | 44, 45 | dropped within 71 s |
| First direct cable | 40 | dropped at 488 s |
| First direct cable | 34 | held 10 minutes |
| Current direct cable | default (full) | dropped at 187 s |
| Current direct cable | 38, 42 | each held 10 minutes |
| Current direct cable | 40 | ran 38 minutes in service with no drops |

Lowering TX power cuts range; giving the radio its own 5 V supply should allow full power again.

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

### MPP's low-latency mode

Not used, because MPP doesn't support it for H.264 or H.265 on the RK3566. This is from reading the
source at the commit we build (`9b56348`), not from a test:

- `base:low_delay` (with `split:mode`) needs the chip's encoder code to implement `part_start` and
  `part_wait`. In `hal_h264e_vepu541.c` and `hal_h265e_vepu541.c`, which the RK3566 uses, both are
  `NULL`, so MPP silently takes the normal path.
- `split:out` = 1 (send each slice as it's finished) is ignored there too: the code waits for the
  whole frame. Newer encoders (`vepu580`, `vepu510`) support it.

`mpph264enc` doesn't expose either setting. `split:mode` alone does cut frames into slices on this
chip, which might limit the damage from a lost packet, but they all arrive together. Low-latency mode
could only save part of the 9 ms encode and send stage anyway; the sensor readout is 17 ms.

### 4 MIPI lanes

We use 2 lanes. The board's 22-pin connector has 4, and Arducam publishes a
[4-lane IMX708 driver](https://docs.arducam.com/Raspberry-Pi-Camera/Native-camera/12MP-IMX708/) with
source, but its timings don't help HDR, which is what we run. Sensor readout at 2304x1296, worked out
from the two drivers' mode tables, not measured:

| Mode | 2 lanes | 4 lanes |
|---|---|---|
| Linear | 17.3 ms | 11.5 ms |
| HDR | 17.4 ms | 17.4 ms |

In linear mode the 2-lane link is the limit: a line takes 12.8 µs to send out of a 13.4 µs line time.
HDR's line timing is the same in both drivers.

It's also not known whether the B0310 wires up lanes 3 and 4. Arducam says not all its IMX708 modules
do, and lists only the B0311. Trying it would need a 22-to-22-pin cable, Arducam's linear mode timing
and `0x0114` = 3 in the driver, its 2-lane check relaxed, and `data-lanes = <1 2 3 4>` in the overlay.
