# Docker Socket Proxy Implementation Plan

**Goal:** only filtered proxies mount the Docker socket; Traefik, Netdata and Homepage use their own proxy.

**Architecture:** role `docker_socket_proxy` renders one compose project with a proxy per enabled service. Each proxy writes a socket file into a folder that its service mounts.

**Spec:** `docs/superpowers/specs/2026-12-30-docker-socket-proxy-design.md`

## Global Constraints

- Only `GET` calls from the spec's table, plus `HEAD /_ping`. No network for the proxies.
- Image `wollomatic/socket-proxy`, pinned, with a `# image:` comment.
- Nothing is applied without the user's approval. A host reboot needs its own approval.

## Interfaces

- `docker_socket_proxy_directory`: holds one folder per service, `<service>/docker.sock`.
- `docker_socket_proxy_mount`: where a service mounts its folder (`/var/run/docker-proxy`).
- `docker_socket_proxy_clients`: list of `name`, `enabled`, `paths`.

## Review Focus

- Traefik starts while its proxy is down: it must find its routes once the proxy is up.
- The proxy stops while Traefik runs: existing routes stay, and new containers are found after it is back.
- Only one of the three roles is in the playbook: the proxies of the others must not be removed by mistake.
- Netdata reads the real socket through `/host/root`: must fail.
- Dry run on a host where the role has never run, and a run with no service enabled: both must pass.

## Tasks

- [x] **1. Role.** `roles/docker_socket_proxy/{defaults,tasks,templates}`. Check: syntax, `docker compose config`, allowed and refused calls.
- [x] **2. Services.** Traefik, Netdata, Homepage: `meta/main.yml` dependency, folder mount, Docker address; Traefik recreated when its configuration changes. Check each against its proxy locally: routes, container names, container status and usage.
- [x] **3. Documentation.** README, `CLAUDE.md`.
- [x] **4. Dry run** on the server, then the Review Focus cases locally.
- [ ] **5. Apply, after approval.** Back up the two old Traefik files first. Check: same routes as before, refused write calls, no other container with the real socket, a repeat run changes nothing.
- [ ] **6. Host reboot, after separate approval.** Repeat the checks of task 5.

**Rollback:** check out the previous roles and apply them again.
