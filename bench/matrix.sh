#!/bin/sh
# The benchmark matrix. Real-time runs are paced at the clip's frame rate (identity
# sync=true) and stream the WFB branch into WFB-NG; throughput runs go as fast as possible.
cd ~/bench
. ./funcs.sh
for fps in 30 60; do
    ./bench.sh rt-wfb-only-$fps $fps "$(src $fps) ! identity sync=true ! tee name=t $(wfb $fps)"
    ./bench.sh rt-wfb+h265rec-$fps $fps "$(src $fps) ! identity sync=true ! tee name=t $(wfb $fps) $(rec265 $fps rt-wfb+h265rec-$fps)"
    ./bench.sh rt-wfb+h264rec-$fps $fps "$(src $fps) ! identity sync=true ! tee name=t $(wfb $fps) $(rec264 $fps rt-wfb+h264rec-$fps)"
    ./bench.sh max-wfb+h265rec-$fps $fps "$(src $fps) ! tee name=t $(wfbnull $fps) $(rec265 $fps max-wfb+h265rec-$fps)"
done
