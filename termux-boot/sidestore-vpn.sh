#!/data/data/com.termux/files/usr/bin/sh
P=/data/data/com.termux/files
export PATH=$P/usr/bin:$P/usr/bin/applets:$PATH
termux-wake-lock
su -c "$P/usr/bin/python3 $P/home/sidestore_vpn.py" >> $P/home/sidestore-vpn.log 2>&1 &
