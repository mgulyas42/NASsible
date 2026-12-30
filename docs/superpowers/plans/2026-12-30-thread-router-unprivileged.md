# Thread Router Without Privileged Mode Implementation Plan

**Goal:** run the Thread border router without `privileged: true`.

**Architecture:** the compose template lists the capabilities; one task writes the host's forwarding settings.

**Spec:** `docs/superpowers/specs/2026-12-30-thread-router-unprivileged-design.md`

## Global Constraints

- Never print the Thread network's dataset or key.
- Only the router's container may be recreated.
- Nothing is applied without the user's approval. A host reboot needs its own approval.

## Review Focus

- A stop that kills the container leaves firewall rules behind: the next start must still work and add no duplicates.
- Host without the `ip_set` modules loaded: the firewall setup must still work. Covered by the reboot in task 5.
- Existing state files owned by another user: must be readable without the capability that ignores file permissions.
- Radio missing or unplugged: the container keeps restarting instead of hanging.
- Dry run on a host without the sysctl file: must pass.

## Tasks

- [x] **1. Measure.** Pinned image with a simulated radio and a new Thread network, in its own network namespace. Compare `privileged` with dropped capabilities: agent becomes leader, `wpan0` has addresses, the same firewall rules and ipsets, a second simulated node joins and can be pinged, no refused operations in the log. Remove capabilities one at a time to find the smallest set.
- [x] **2. Role.** `roles/homeassistant/templates/docker-compose.yaml.j2`: remove `privileged`, add `cap_drop: [ALL]` and the measured `cap_add` with comments. `roles/homeassistant/tasks/homeassistant.yml`: forwarding task, only when the router is enabled.
- [x] **3. Check.** Syntax check, `docker compose config`, the Review Focus cases, dry run on the server.
- [x] **4. Apply, after approval.** Back up `/var/lib/otbr` first. Check: `privileged` is false, same Thread network, role `leader` or `router`, the SRP services and Matter nodes that were available before are available again, other containers not restarted, a repeat run changes nothing.
- [ ] **5. Host reboot, after separate approval.** Repeat the checks of task 4.

**Rollback:** check out the previous role and apply it again. The Thread network's data does not change; the backup is only for damage.
