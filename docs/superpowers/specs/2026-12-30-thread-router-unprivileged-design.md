# Thread border router without privileged mode

**Issue:** #27

**Why:** `privileged: true` gives the container every host device and capability, and turns off most of Docker's isolation. The router needs very little of that.

**Goal:** the `openthread` service of the `homeassistant` role runs with only the devices and capabilities it needs, and keeps its Thread network.

**Not included:** the other services, the router's image version, how the host accepts router advertisements.

## Approaches

1. **Drop all capabilities and add back the ones shown to be needed (chosen).** Smallest set of permissions; an image update could need another one.
2. Remove `privileged` and keep Docker's default capabilities. Simpler, but keeps permissions the router does not use.
3. Keep `privileged` and document why. Only if neither of the others works.

## What the router needs

The [official guide](https://openthread.io/guides/border-router/build) runs it with `NET_ADMIN`, `/dev/net/tun`, the radio device and host networking, without `privileged`. IP forwarding is set on the host. It does not say which of Docker's default capabilities are needed, so this was measured with a simulated radio:

| Capabilities | Result |
|---|---|
| `privileged` | leader; a second node joins and can be pinged |
| `NET_ADMIN`, `NET_RAW` | the same, with identical firewall rules |
| only `NET_ADMIN` | does not start: no raw sockets for ICMPv6 |
| only `NET_RAW` | does not start: no `wpan0` and no firewall rules |

With the two capabilities it also restarts after a forced kill without duplicate rules, and removes its rules when stopped.

## Design

- The template drops all capabilities and adds back the measured set. Each one has a comment.
- When the router is enabled, the role turns on IPv4 and IPv6 forwarding on the host, in the file OpenThread's own setup script uses (`/etc/sysctl.d/60-otbr-ip-forward.conf`). The container cannot do it: `/proc/sys` is read-only there.
- The role does not undo that setting when the router is disabled, because Docker and other services need it too.
