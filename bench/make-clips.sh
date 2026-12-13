#!/bin/sh
# Make the test clips (run anywhere with ffmpeg, then copy them to ~/bench on the board):
# 30 s 1080p30/60 testsrc2 with temporal noise for the load runs, and a clean CRF 10 clip
# for quality comparisons.
for fps in 30 60; do
    ffmpeg -y -f lavfi -i "testsrc2=size=1920x1080:rate=$fps,noise=alls=12:allf=t+u,format=yuv420p" \
        -t 30 -c:v libx264 -b:v 30M src1080p$fps.mp4
done
ffmpeg -y -f lavfi -i "testsrc2=size=1920x1080:rate=30,format=yuv420p" -t 12 -c:v libx264 -crf 10 clean1080p30.mp4
