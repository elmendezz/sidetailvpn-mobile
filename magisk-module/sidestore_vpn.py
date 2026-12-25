#!/data/data/com.termux/files/usr/bin/python3
"""SideTailVPN Mobile v2 — stateless 10.7.0.1 reflector + self-announcement.

Mirrors xddxdd/sidestore-vpn (swap src/dst IPv4 for packets to 10.7.0.1),
plus Android policy/firewall fixes and self-announcement:
  * advertises the 10.7.0.1/32 subnet route on Tailscale (NoSNAT, inbound allowed)
  * answers mDNS/DNS-SD queries for _sidetailvpn._tcp.local on the LAN
"""
import ctypes
import fcntl
import os
import socket
import struct
import subprocess
import threading
import time

TUNSETIFF = 0x400454CA
IFF_TUN = 0x0001
IFF_NO_PI = 0x1000
TARGET = socket.inet_aton("10.7.0.1")
TS_SOCK = "/data/tailscale/tailscaled.sock"
TS_BIN = "/system/bin/tailscale"
SERVICE = "_sidetailvpn._tcp.local"
INSTANCE = "sidetailvpn._sidetailvpn._tcp.local"
MDNS_GRP = "224.0.0.251"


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


def android_setup():
    subprocess.run(["ip", "link", "set", "sidestore", "up"], check=True)
    subprocess.run(["ip", "addr", "flush", "dev", "sidestore"], check=True)
    subprocess.run(["ip", "addr", "add", "10.7.0.0", "peer", "10.7.0.1/32", "dev", "sidestore"], check=True)
    subprocess.run(["sysctl", "-w", "net.ipv4.ip_forward=1"], check=True)
    rules = subprocess.check_output(["ip", "rule"])
    for pref, match in ((500, "from all lookup main"),
                        (550, "from 10.7.0.1 lookup 52"),
                        (600, "from all lookup wlan0")):
        if match.encode() not in rules:
            subprocess.run(["ip", "rule", "add", "pref", str(pref)] + match.split(), check=True)
    for direction in ("-d", "-s"):
        rule = ["iptables", "-C", "FORWARD", direction, "10.7.0.1", "-j", "ACCEPT"]
        if subprocess.run(rule, capture_output=True).returncode != 0:
            subprocess.run(rule[:2] + ["-I", "FORWARD", "1"] + rule[3:], check=True)


def announce_tailscale():
    """Self-announce the 10.7.0.1/32 subnet route once tailscaled is up."""
    for _ in range(90):
        if os.path.exists(TS_SOCK) and os.path.exists("/sys/class/net/tailscale0"):
            break
        time.sleep(1)
    else:
        return
    subprocess.run([TS_BIN, "--socket=" + TS_SOCK, "set",
                    "--advertise-routes=10.7.0.1/32",
                    "--snat-subnet-routes=false",
                    "--shields-up=false",
                    "--netfilter-mode=off"], capture_output=True)


def dns_name(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.strip(".").split(".")) + b"\0"


def rr(name, rtype, rdata, ttl=120):
    return dns_name(name) + struct.pack("!HHIH", rtype, 1, ttl, len(rdata)) + rdata


def mdns_announcer():
    """Minimal mDNS/DNS-SD responder advertising the 10.7.0.1 endpoint on LAN."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except OSError:
        pass
    sock.bind(("", 5353))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                    struct.pack("=4s4s", socket.inet_aton(MDNS_GRP), socket.inet_aton("0.0.0.0")))
    answers = [
        rr(SERVICE, 12, dns_name(INSTANCE)),  # PTR
        rr(INSTANCE, 33, struct.pack("!HHH", 0, 0, 49152) + dns_name("sidetailvpn.local")),  # SRV
        rr(INSTANCE, 16, bytes([18]) + b"device_ip=10.7.0.1"),  # TXT
        rr("sidetailvpn.local", 1, TARGET),  # A
    ]
    ptr_meta = rr("_services._dns-sd._udp.local", 12, dns_name(SERVICE))
    while True:
        try:
            data, addr = sock.recvfrom(2048)
        except OSError:
            continue
        if len(data) < 12 or (data[2] & 0x80):
            continue
        txid, qdcount = struct.unpack("!HH", data[:4])
        pos, names = 12, []
        for _ in range(qdcount):
            labels = []
            while pos < len(data):
                ln = data[pos]
                pos += 1
                if ln == 0:
                    break
                labels.append(data[pos:pos + ln].decode(errors="ignore"))
                pos += ln
            if pos + 4 > len(data):
                break
            qtype = struct.unpack("!H", data[pos:pos + 2])[0]
            pos += 4
            names.append((".".join(labels).lower().rstrip("."), qtype))
        if not names:
            continue
        recs = []
        for name, qtype in names:
            if qtype in (12, 255) and name in (SERVICE, "_services._dns-sd._udp.local"):
                recs.extend(answers)
                recs.append(ptr_meta)
            elif qtype == 255:
                recs.extend(answers)
        if recs:
            pkt = struct.pack("!HHHHHH", txid, 0x8400, 0, len(recs), 0, 0) + b"".join(recs)
            sock.sendto(pkt, (addr[0], addr[1]))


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
    android_setup()
    threading.Thread(target=announce_tailscale, daemon=True).start()
    threading.Thread(target=mdns_announcer, daemon=True).start()
    while True:
        out = swap_packet(os.read(fd, 2048))
        if out:
            os.write(fd, out)


if __name__ == "__main__":
    main()
