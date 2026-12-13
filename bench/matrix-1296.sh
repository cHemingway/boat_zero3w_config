#!/bin/sh
# IMX708 full binned frame (2304x1296) recorded while 720p streams into WFB-NG. On the camera the
# ISP's self path makes the 720p copy for free; here the WFB encoder scales the decoded frame.
cd ~/bench
. ./funcs.sh
./bench.sh rt-1296-wfb30-only 30 "$(src1296 30) ! identity sync=true ! tee name=t $(wfb 30)"
./bench.sh rt-1296-wfb30+h265rec 30 "$(src1296 30) ! identity sync=true ! tee name=t $(wfb 30) $(rec265 30 rt-1296-wfb30+h265rec)"
./bench.sh rt-1296-wfb30+h264rec 30 "$(src1296 30) ! identity sync=true ! tee name=t $(wfb 30) $(rec264 30 rt-1296-wfb30+h264rec 51)"
# As fast as it goes: the wall time gives the frame-rate ceiling for this pair.
./bench.sh max-1296-wfb+h265rec 30 "$(src1296 30) ! tee name=t $(wfbnull 30) $(rec265 30 max-1296-wfb+h265rec)"
./bench.sh max-1296-wfb+h264rec 30 "$(src1296 30) ! tee name=t $(wfbnull 30) $(rec264 30 max-1296-wfb+h264rec 51)"
