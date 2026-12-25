# SideTailVPN Mobile

Run the `xddxdd/sidestore-vpn` stateless reflector **on a rooted Android phone**, reachable through **Tailscale**, so your iPhone can keep Tailscale enabled while refreshing SideStore.

iOS only allows one VPN at a time. StosVPN / LocalDevVPN (the VPN bundled with SideStore) conflicts with Tailscale, and the upstream `ghcr.io/xddxdd/sidestore-vpn` image has no `armv7` build for 32-bit Android. This project reimplements the same packet reflection in ~60 lines of stdlib Python and combines it with a kernel-mode Tailscale subnet router on the phone.

## Requirements

- **Rooted Android phone** with **Magisk** and a kernel-mode Tailscale setup (e.g. `tailscale_systemless` Magisk module shipping `/system/bin/tailscaled`). Kernel TUN is mandatory: userspace/netstack Tailscale terminates connections and rewrites source IPs, which breaks the reflection.
- **Termux** + **Termux:Boot** with Python 3 (`pkg install python`), plus `ip` and `iptables` (available on Android/toybox) and `/dev/net/tun` (`c 10 200`).
- A **Tailscale account** with the Android node approved as a subnet router for `10.7.0.1/32`, with **NoSNAT** (`--snat-subnet-routes=false`) and inbound connections allowed (`--shields-up=false`).
- **SideStore on the iPhone in Remote Endpoint mode**, configured as:
  - **IP:** `10.7.0.1`
  - **Remote port:** leave empty (automatic)
  - **Reachable:** `Yes` — this is the indicator that the endpoint is configured correctly.
- Tailscale connected on the iPhone. No router static route and no local VPN on the iPhone are needed.

## What it does

`sidestore_vpn.py` creates a TUN interface named `sidestore` addressed `10.7.0.0 peer 10.7.0.1/32` and runs an infinite stateless loop:

1. For every IPv4 packet whose destination is `10.7.0.1`, it **swaps the source and destination IPv4 addresses**, recomputes the IPv4 header checksum, and writes the packet back to the TUN.
2. All other packets are dropped.

This mirrors `src/main.rs` of `xddxdd/sidestore-vpn`. Ports are **not** swapped, so a SideStore connection `10.7.0.0:12345 -> 10.7.0.1:54321` arrives back as `10.7.0.1:12345 -> 10.7.0.0:54321`: the iPhone receives an inbound connection from its virtual "iTunes computer" at `10.7.0.1`. There is no NAT, no conntrack, and no stateful firewall in the path (see the upstream README warning about stateful NAT layers).

### Android-specific glue

| Change | Reason |
|---|---|
| `sysctl -w net.ipv4.ip_forward=1` | Enable forwarding between `tailscale0` and `sidestore` |
| `ip rule add pref 500 from all lookup main` | Android policy routing ends with `32000: from all unreachable` before `main`, so unmatched forwarded traffic would be dropped |
| `ip rule add pref 550 from 10.7.0.1 lookup 52` | Reflected replies (`src 10.7.0.1`) must be routed to Tailscale peers via Tailscale's routing table (52) |
| `ip rule add pref 600 from all lookup wlan0` | Android's default route lives in the `wlan0` table; needed for `tailscaled` to reach the control plane |
| `iptables -I FORWARD 1 -s/-d 10.7.0.1 -j ACCEPT` | Android's `tetherctrl_FORWARD` chain ends in a catch-all DROP |
| `os.read(fd, 2048)` | On older Android kernels (e.g. 4.14), reading 65536 bytes from TUN fails with `EFAULT (Bad address)` |

### Traffic path

```
iPhone SideStore (Remote Endpoint 10.7.0.1)
  -> Tailscale tunnel
  -> Android tailscale0 (kernel mode, NoSNAT)
  -> ip rule 550/5270 -> table 52 -> route 10.7.0.1/32 dev sidestore
  -> sidestore_vpn.py swaps src/dst IPv4 + recomputes checksum
  -> TUN injects reply with src 10.7.0.1
  -> ip rule 550 from 10.7.0.1 lookup 52 (Tailscale peer route)
  -> tailscale0 -> iPhone listener receives SYN from 10.7.0.1
```

## Installation (phone only)

1. **Termux reflector** (run as the `u0_a8` / Termux user):
   ```sh
   cp sidestore_vpn.py /data/data/com.termux/files/home/sidestore_vpn.py
   chmod 700 /data/data/com.termux/files/home/sidestore_vpn.py
   ```
2. **Termux:Boot** (runs the reflector automatically at boot):
   ```sh
   mkdir -p /data/data/com.termux/files/home/.termux/boot
   cp termux-boot/sidestore-vpn.sh /data/data/com.termux/files/home/.termux/boot/sidestore-vpn.sh
   chmod 700 /data/data/com.termux/files/home/.termux/boot/sidestore-vpn.sh
   ```
   Install Termux:Boot (F-Droid), then exempt both `com.termux` and `com.termux.boot` from battery optimization / Doze.
3. **Magisk kernel-mode Tailscale**: in your `tailscale_systemless` Magisk module, replace `service.sh` with `magisk/service.sh` (keep its original `module.prop` and Tailscale binary), then reboot. It creates `/dev/net/tun` if missing, installs the three `ip rule` entries and starts `tailscaled --tun=tailscale0`.
4. **Tailscale console**: open https://login.tailscale.com/admin/machines and approve the subnet route `10.7.0.1/32` (and `192.168.1.0/24` if you also want LAN access) for the Android node.
5. **Tailscale prefs on the phone** (persisted in `/data/tailscale/tailscaled.state`):
   ```sh
   tailscale set --advertise-routes=10.7.0.1/32 --snat-subnet-routes=false --shields-up=false --netfilter-mode=off
   ```
   Confirm `tailscale status --self` is online and `ip link show tailscale0` exists.
6. **iPhone / SideStore**: connect Tailscale, open SideStore's Remote Endpoint settings and set **IP = `10.7.0.1`**, **Remote port = empty**, wait until **Reachable = `Yes`**, then refresh SideStore.

## Troubleshooting

- **Reachable: No** — check `tailscale status`, that `10.7.0.1/32` is approved in the Tailscale console, `NoSNAT=true`, `ShieldsUp=false`, `ip rule`, `iptables -L FORWARD -v -n`, `/data/tailscale/log_boot.txt` and `/data/data/com.termux/files/home/sidestore-vpn.log`.
- **`setting link attributes: setsockopt: protocol not available`** in `tailscaled` log is non-fatal on Samsung 4.14 kernels; `tailscale0` still comes up if the `ip rule` entries above are present.
- **`route get 10.7.0.1` must return `dev sidestore`** and **`route get <iPhone Tailscale IP> from 10.7.0.1 iif sidestore` must return `dev tailscale0 table 52`**.

## V2 — Magisk module ZIP (built locally, not yet released)

V2 packages everything into a single **Magisk module ZIP** (`sidetailvpn-mobile-V2.zip`) so Termux, Termux:Boot and manual `ip rule` / `tailscaled` setup are no longer required.

Contents of the module (`/data/adb/modules/sidetailvpn_mobile/`):

| File | Role |
|---|---|
| `module.prop` | Magisk module metadata (`id=sidetailvpn_mobile`, `version=v2.0`) |
| `service.sh` | Waits for boot, ensures `/dev/net/tun`, installs `ip rule` 500/550/600, starts kernel-mode `tailscaled --tun=tailscale0`, then launches `sidestore_vpn.py` with Termux Python (no Termux:Boot needed) |
| `sidestore_vpn.py` | V1 reflector core + `android_setup()` (idempotent `ip_forward`, rules and `iptables FORWARD` ACCEPT) + `announce_tailscale()` + `mdns_announcer()` |

**Self-announcement (what "discover itself" can and cannot do):**

- On boot, `announce_tailscale()` waits up to 90 seconds for the Tailscale socket and `tailscale0`, then applies `tailscale set --advertise-routes=10.7.0.1/32 --snat-subnet-routes=false --shields-up=false --netfilter-mode=off` automatically. No manual phone configuration after reboot.
- `mdns_announcer()` answers DNS-SD queries on the LAN for `_sidetailvpn._tcp.local`, advertising `device_ip=10.7.0.1` and `sidetailvpn.local -> 10.7.0.1`.
- **Honest limitation from SideStore's source (`ConnectionConfigView.swift`)**: in Remote Endpoint mode (`Use Local VPN` OFF), SideStore requires a manually entered **Device IP** and has no auto-discovery for it; its Bonjour `_remotepairing._tcp` auto-discovery only covers the Optional RemotePair Port on the iPhone's `lo0`, and Tailscale does not relay mDNS across the tailnet. So the iPhone still needs `10.7.0.1` typed **once** in SideStore, and Tailscale subnet route `10.7.0.1/32` still needs **one-time approval** in the admin console. After that, the phone announces and configures itself on every boot with zero manual steps on the phone.

**Install V2:** flash `sidetailvpn-mobile-V2.zip` in Magisk and reboot (disable or remove the older `tailscale_systemless` module first so only one `tailscaled` instance runs). Approve `10.7.0.1/32` once in https://login.tailscale.com/admin/machines. Set SideStore Remote Endpoint IP `10.7.0.1`, remote port empty, and wait for `Reachable: Yes`.

## Roadmap

V2 Magisk ZIP with self-announcement is implemented locally; V3 will explore automatic endpoint discovery on the iPhone side if SideStore ever exposes it for Remote Endpoint mode.

## Credits

- [xddxdd/sidestore-vpn](https://github.com/xddxdd/sidestore-vpn) — original stateless reflector and Tailscale subnet-router design.
- [SideStore/StosVPN](https://github.com/SideStore/StosVPN) and `jkcoxson/LocalDevVPN` — original `10.7.0.0` ↔ `10.7.0.1` address rewrite inside iOS.
