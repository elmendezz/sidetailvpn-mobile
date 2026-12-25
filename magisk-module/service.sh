#!/system/bin/sh
# SideTailVPN Mobile v2 — Magisk module boot script
until [ "$(getprop sys.boot_completed)" = "1" ]; do
    sleep 2
done
sleep 5

MOD=/data/adb/modules/sidetailvpn_mobile
PY=/data/data/com.termux/files/usr/bin/python3

mkdir -p /dev/net
if [ ! -c /dev/net/tun ]; then
    mknod /dev/net/tun c 10 200
    chmod 600 /dev/net/tun
fi

# Android policy routing: main first, reflected replies via Tailscale table 52,
# wlan0 table for the Tailscale control plane.
ip rule add pref 500 from all lookup main 2>/dev/null
ip rule add pref 550 from 10.7.0.1 lookup 52 2>/dev/null
ip rule add pref 600 from all lookup wlan0 2>/dev/null

export XDG_CACHE_HOME=/data/local/tmp/tailscale-cache
mkdir -p "$XDG_CACHE_HOME" "/data/tailscale"

if [ -x /system/bin/tailscaled ]; then
    /system/bin/tailscaled --state=/data/tailscale/tailscaled.state \
                           --socket=/data/tailscale/tailscaled.sock \
                           --tun=tailscale0 > /data/tailscale/log_boot.txt 2>&1 &
fi

if [ -x "$PY" ]; then
    nohup "$PY" "$MOD/sidestore_vpn.py" >> /data/local/tmp/sidetailvpn.log 2>&1 &
fi
