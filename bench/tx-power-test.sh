#!/bin/bash
# Find the highest TX power the radio holds without dropping off USB. Run on the board, as root:
#   sudo bench/tx-power-test.sh SECONDS IDX [IDX...]     e.g. sudo bench/tx-power-test.sh 600 34 38
# For each TX power index (88XXau_wfb's rtw_tx_pwr_idx_override, 0-63), reloads the driver with
# it, runs WFB-NG with the camera stream going and reports the first USB disconnect, or "stable"
# if there is none in SECONDS. Short runs miss slow failures (index 40 held 150 s but dropped at
# 488 s), so confirm a level with 600 or more. Restores the configured index
# (/etc/modprobe.d/wfb.conf, TX_POWER_IDX in pyinfra/wfb_ng.py) and WFB-NG at the end.
[ $# -ge 2 ] || { echo "usage: $0 SECONDS IDX [IDX...]" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "$0: run as root" >&2; exit 1; }
secs=$1; shift
unit=$(systemctl list-units --all --plain --no-legend 'wifibroadcast@*' | awk 'NR == 1 { print $1 }')
[ -n "$unit" ] || { echo "$0: no wifibroadcast@ unit" >&2; exit 1; }

radio() {  # the network interface bound to 88XXau_wfb, once it exists
    for d in /sys/class/net/*; do
        [ "$(basename "$(readlink "$d/device/driver" 2>/dev/null)")" = rtl88xxau_wfb ] && {
            basename "$d"; return; }
    done
}
reload() {  # reload the driver (with any extra options) and wait for the radio
    systemctl stop "$unit"
    modprobe -r 88XXau_wfb; sleep 2
    modprobe 88XXau_wfb "$@"
    for _ in $(seq 30); do [ -n "$(radio)" ] && break; sleep 1; done
    sleep 3
}
drops() { dmesg | grep -c "USB disconnect"; }

trap 'echo "restoring the configured TX power"; reload; systemctl start "$unit"' EXIT
for idx in "$@"; do
    reload rtw_tx_pwr_idx_override="$idx"
    d0=$(drops)
    systemctl start "$unit"; t0=$(date +%s)
    while [ $(( $(date +%s) - t0 )) -lt "$secs" ] && [ "$(drops)" -le "$d0" ]; do sleep 2; done
    el=$(( $(date +%s) - t0 ))
    if [ "$el" -ge "$secs" ]; then r="stable for ${secs} s"; else r="dropped off USB at ${el} s"; fi
    iface=$(radio)
    echo "index $idx: $r (${iface:-radio gone})"
done
