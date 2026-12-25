#!/system/bin/sh
until [ "$(getprop sys.boot_completed)" = "1" ]; do
    sleep 2
done
sleep 5

mkdir -p /dev/net
if [ ! -c /dev/net/tun ]; then
    mknod /dev/net/tun c 10 200
    chmod 600 /dev/net/tun
fi

export XDG_CACHE_HOME=/data/local/tmp/tailscale-cache
mkdir -p "$XDG_CACHE_HOME" "/data/tailscale"

# Android default route lives in wlan0 table; main-only rules make controlplane unreachable
ip rule add pref 500 from all lookup main 2>/dev/null
ip rule add pref 550 from 10.7.0.1 lookup 52 2>/dev/null
ip rule add pref 600 from all lookup wlan0 2>/dev/null

/system/bin/tailscaled --state=/data/tailscale/tailscaled.state \
                       --socket=/data/tailscale/tailscaled.sock \
                       --tun=tailscale0 > /data/tailscale/log_boot.txt 2>&1 &
