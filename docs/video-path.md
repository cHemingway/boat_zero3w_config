# Camera video path: copies vs pointers

How a frame gets from the IMX708 to the WFB-NG radio and the SD card recording
(`wfb-camera`, see [pyinfra/camera.py](../pyinfra/camera.py)), and where the data is copied in RAM.

![Video path: userspace, kernel, RAM and hardware, with copies and pointers marked](video-path.svg)

Arrows: coral solid means a new copy is written to RAM. Purple dashed means only a pointer is passed:
a dmabuf file descriptor, or a reference to the same GStreamer buffer. Grey solid means hardware reads
the data in place (or, sensor to ISP, streams it on-chip). Grey dotted is control, not video.

## Data written to RAM per frame

Main path at 2304x1296 and self path at 720p, both NV12 at 30 fps; H.265 recording at 20 Mbit/s and
H.264 WFB stream at 4 Mbit/s.

| Data | Written by | Size per frame | Write rate |
|---|---|---|---|
| Main NV12 frame (2304x1296) | ISP (DMA) | 4.5 MB | ~134 MB/s |
| Self NV12 frame (720p) | ISP (DMA) | 1.4 MB | ~41 MB/s |
| Bitstreams (H.265 + H.264) | RKVENC (DMA) | ~83 KB + ~17 KB | ~3 MB/s |
| Copy out of the MPP buffer | CPU, in `mppenc` (`gst_buffer_fill`) | ~100 KB | ~3 MB/s |
| Recording | CPU: TS muxing, then `write()` into the page cache | ~83 KB × 2 copies | ~5 MB/s |
| 720p stream | CPU: `udpsink` → socket buffer, wfb-ng reads it back, FEC, inject → socket buffer, Realtek transmit buffer | ~17 KB × about 4, plus FEC parity | ~2–3 MB/s |

Raw sensor data never reaches RAM: the ISP runs online (`isOnline:1` in the rkaiq log) and takes the
CSI stream directly. The large frames are written once each, by the ISP, and RKVENC reads them where
they are. Every CPU copy is of compressed data, under 15 MB/s altogether. The one full-frame CPU copy
there was, `v4l2src` handing the encoder NV12M (Y and UV in separate buffers) so that `mppenc` had to
copy each frame, is gone thanks to the `v4l2-contig` shim. Before the shim the recording dropped
frames (about 26 fps instead of 30).

## DDR bandwidth

The Radxa ZERO 3W has LPDDR4 on a 32-bit bus. The kernel's DDR frequency scaling (`dmc_ondemand`,
`/sys/class/devfreq/dmc`) picks 324, 528, 780 or 1056 MHz by load. At 1056 MHz (2112 MT/s × 4 bytes)
the theoretical peak is **8.4 GB/s**.

Measured on the board with a 64 MB `memcpy`/`memset` test, DDR at 1056 MHz:

| Test | Bandwidth |
|---|---|
| `memset` (write only) | 7.8 GB/s |
| `memcpy` (read + write counted) | 6.0–6.1 GB/s |

The camera path's DMA traffic is a small fraction of that. The ISP writes ~175 MB/s, and RKVENC reads
the same frames plus its reference frames, likely a few hundred MB/s more. That's under 10% of the
measured bandwidth, so memory bandwidth isn't a limit for recording plus streaming.
