#!/data/data/com.termux/files/usr/bin/python3
"""sidestore-vpn: swap src/dst IPv4 on packets addressed to 10.7.0.1."""
import ctypes
import fcntl
import os
import socket
import struct
import subprocess

TUNSETIFF = 0x400454CA
IFF_TUN = 0x0001
IFF_NO_PI = 0x1000
TARGET = socket.inet_aton("10.7.0.1")


def checksum(data):
    if len(data) % 2:
        data += b"\0"
    s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while s >> 16:
        s = (s & 0xffff) + (s >> 16)
    return (~s) & 0xffff


def swap_packet(pkt):
    if len(pkt) < 20 or (pkt[0] >> 4) != 4:
        return None
    ihl = (pkt[0] & 0x0f) * 4
    if ihl < 20 or len(pkt) < ihl or pkt[16:20] != TARGET:
        return None
    out = bytearray(pkt)
    out[12:16], out[16:20] = pkt[16:20], pkt[12:16]
    out[10:12] = b"\0\0"
    struct.pack_into("!H", out, 10, checksum(out[:ihl]))
    return bytes(out)


def main():
    fd = os.open("/dev/net/tun", os.O_RDWR)
    buf = ctypes.create_string_buffer(b"sidestore", 40)
    struct.pack_into("=H", buf, 16, IFF_TUN | IFF_NO_PI)
    try:
        fcntl.ioctl(fd, TUNSETIFF, buf, True)
    except OSError as e:
        if e.errno == 16:  # already running
            return
        raise
    subprocess.run(["ip", "link", "set", "sidestore", "up"], check=True)
    subprocess.run(["ip", "addr", "flush", "dev", "sidestore"], check=True)
    subprocess.run(["ip", "addr", "add", "10.7.0.0", "peer", "10.7.0.1/32", "dev", "sidestore"], check=True)
    subprocess.run(["sysctl", "-w", "net.ipv4.ip_forward=1"], check=True)
    # Android ip rules skip main and end in unreachable before main; forwarded traffic needs main
    if b"from all lookup main" not in subprocess.check_output(["ip", "rule"]):
        subprocess.run(["ip", "rule", "add", "pref", "500", "lookup", "main"], check=True)
    # Reflected replies (src 10.7.0.1) must leave via Tailscale peers in table 52
    if b"from 10.7.0.1 lookup 52" not in subprocess.check_output(["ip", "rule"]):
        subprocess.run(["ip", "rule", "add", "pref", "550", "from", "10.7.0.1", "lookup", "52"], check=True)
    # Android tetherctrl_FORWARD drops forwarded packets by default
    for direction in ("-d", "-s"):
        rule = ["iptables", "-C", "FORWARD", direction, "10.7.0.1", "-j", "ACCEPT"]
        if subprocess.run(rule, capture_output=True).returncode != 0:
            subprocess.run(rule[:2] + ["-I", "FORWARD", "1"] + rule[3:], check=True)
    while True:
        out = swap_packet(os.read(fd, 2048))
        if out:
            os.write(fd, out)


if __name__ == "__main__":
    main()
