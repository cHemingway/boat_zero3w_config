#!/bin/sh
# Dual-encode benchmark. Usage: bench.sh NAME FPS PIPELINE...
# Samples CPU, encoder load and temperature once a second while gst-launch runs.
name=$1 fps=$2; shift 2
out=$HOME/bench/results; mkdir -p "$out"; log=$out/$name
echo 1000 | sudo tee /proc/mpp_service/load_interval >/dev/null
wfb_dropped() { timeout 3 python3 -c '
import socket,json
for line in socket.create_connection(("127.0.0.1",8102)).makefile():
    try: m=json.loads(line)
    except ValueError: continue
    if m.get("id")=="video tx":
        p=m["packets"]; print(p["incoming"][1], p["injected"][1], p["dropped"][1]); break'; }
w0=$(wfb_dropped)
( prev=$(head -1 /proc/stat)
  while sleep 1; do
    cur=$(head -1 /proc/stat)
    echo "$prev
$cur" | awk '{t=0; for(i=2;i<=NF;i++) t+=$i; idle=$5+$6; if(NR==1){t0=t;i0=idle} else printf "cpu %.0f ", 100*(1-(idle-i0)/(t-t0))}'
    prev=$cur
    printf "temp %s " "$(($(cat /sys/class/thermal/thermal_zone0/temp)/1000))"
    sudo cat /proc/mpp_service/load | tr -s ' \n' ' '; echo
  done ) > "$log.samples" 2>&1 &
sampler=$!
start=$(date +%s.%N)
gst-launch-1.0 -e $* > "$log.gst" 2>&1; rc=$?
end=$(date +%s.%N)
kill $sampler
w1=$(wfb_dropped)
echo "== $name  rc=$rc  wall=$(echo "$end - $start" | bc | cut -c1-5)s"
awk '{c+=$2; if($2>cm)cm=$2; if($4>tm)tm=$4; n++} END {printf "cpu avg %.0f%% max %.0f%%  temp max %dC\n", c/n, cm, tm}' "$log.samples"
for blk in rkvenc vepu rkvdec; do
    grep -o "$blk load: [0-9.]*% utilization: [0-9.]*%" "$log.samples" | awk -v b=$blk '{u=$5+0; s+=u; if(u>m)m=u; n++} END {if(n) printf "%s util avg %.0f%% max %.0f%%   ", b, s/n, m}'
done; echo
if [ -n "$w0" ] && [ -n "$w1" ]; then
    set -- $w0 $w1; echo "wfb video tx: +$(($4-$1)) rtp in, +$(($5-$2)) injected, +$(($6-$3)) dropped"
fi
for f in "$out/$name".mkv; do
    [ -e "$f" ] || continue
    frames=$(/usr/lib/jellyfin-ffmpeg/ffprobe -v error -count_packets -select_streams v:0 -show_entries stream=nb_read_packets -of csv=p=0 "$f")
    echo "recorded: $frames frames, $(du -m "$f" | cut -f1) MB, $(echo "scale=1; $(stat -c %s "$f")*8/1000000/($frames/$fps)" | bc) Mbit/s"
    rm -f "$f"
done
grep -iE "error|warn" "$log.gst" | grep -v mpp_info | head -5
