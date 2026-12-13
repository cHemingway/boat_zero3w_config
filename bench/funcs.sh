# Pipeline fragments for matrix.sh: decoded 1080p source, 720p H.264 WFB branch, recording branches.
R=$HOME/bench/results
src() { echo "filesrc location=src1080p$1.mp4 ! qtdemux ! h264parse ! mppvideodec"; }
src1296() { echo "filesrc location=src1296p$1.mp4 ! qtdemux ! h264parse ! mppvideodec"; }
wfb() { echo "t. ! queue max-size-buffers=4 ! mpph264enc width=1280 height=720 bps=4000000 rc-mode=cbr gop=$1 ! h264parse config-interval=-1 ! rtph264pay mtu=1400 pt=96 ! udpsink host=127.0.0.1 port=5602 sync=false"; }
wfbnull() { echo "t. ! queue max-size-buffers=4 ! mpph264enc width=1280 height=720 bps=4000000 rc-mode=cbr gop=$1 ! fakesink sync=false"; }
rec265() { echo "t. ! queue max-size-buffers=4 ! mpph265enc bps=20000000 rc-mode=vbr gop=$(($1*2)) ! h265parse ! matroskamux ! filesink location=$R/$2.mkv"; }
# Optional 3rd argument: H.264 level (default 4.2; 2304x1296 needs 5.1).
rec264() { echo "t. ! queue max-size-buffers=4 ! mpph264enc bps=25000000 rc-mode=vbr profile=high level=${3:-42} gop=$(($1*2)) ! h264parse ! matroskamux ! filesink location=$R/$2.mkv"; }
