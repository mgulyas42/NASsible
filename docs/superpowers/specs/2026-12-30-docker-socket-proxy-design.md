# Limit Docker socket access with a socket proxy

**Issue:** #26

**Why:** whoever can use the Docker socket can start a container that controls the host. Mounting it `:ro` protects the file, not the commands sent through it. The `traefik`, `netdata` and `homepage` roles mount it, and only need to read a few things.

**Goal:** only the proxies mount the Docker socket. Each service can make just the read calls it needs, and works as before.

**Not included:** Netdata's other broad access (host root read-only, `pid: host`, `SYS_ADMIN`), and environment variables shown in container details (#25).

## Approaches

1. **One [`wollomatic/socket-proxy`](https://github.com/wollomatic/socket-proxy) per service, over a socket file (chosen).** Exact calls per service and no network port. One small container per enabled service.
2. One shared proxy of the same kind. One container, but every service gets the calls of all three.
3. `tecnativa/docker-socket-proxy` on a `127.0.0.1` port, as the issue suggested. It filters by the start of the path: with `CONTAINERS=1`, `GET /containers/<name>/archive` returned a secret file mounted in another container. Any local process can also reach the port.

## Allowed calls

Only `GET`, plus `HEAD /_ping`, with or without the API version in front. Everything else is refused.

| Service | Calls |
|---|---|
| Traefik | `_ping`, `version`, `events`, `containers/json`, `containers/<id>/json` |
| Netdata | `_ping`, `info`, `images/json`, `containers/json`, `containers/<id>/json` |
| Homepage | `_ping`, `containers/json`, `containers/<id>/json`, `containers/<id>/stats` |

The lists come from the clients' source code. Testing each client against its proxy confirms them; a call is added only if a function in use needs it.

## Design

- **New role `docker_socket_proxy`.** One compose project with one proxy for each enabled service. Disabling a service removes its proxy; with none enabled, the project is removed.
- **Each proxy** has no network, a read-only filesystem, no capabilities and `no-new-privileges`. It runs as an unprivileged user with a small memory limit, and has the `docker` group only to open the real socket.
- **Socket files:** each proxy writes `docker.sock` into its own folder under the role's data directory. The folder and socket are open only to the proxy's own user and group (65534), so a service does not need the `docker` group.
- **Services** mount that folder read-only, not the file, so they find the new socket after a proxy restart. Their Docker address is set to it: `endpoint` in Traefik's configuration, `DOCKER_HOST` for Netdata, `docker.yaml` for Homepage.
- **Netdata** also sees the host's filesystem under `/host/root`, including the real socket. That path is covered with `/dev/null`, or it could go around its proxy.
- **The three roles depend on the new role** (`meta/main.yml`), so the proxy is there first, also when only one service is applied.
- **If Docker's socket stops answering,** the proxy stops itself and Docker restarts it.
- **Traefik** is recreated when its configuration changes, because Compose does not notice that. Sites are unreachable for a few seconds.

## Risks to test

- Traefik starts before its proxy, or the proxy stops: existing routes should stay, and new containers should be found once it is back.
- Netdata does not run its collectors as root, so it must be able to open the socket.
- A forced kill leaves the old socket file behind. Already tested: the proxy replaces it, and a client that mounted the folder reconnects.

## Done when

- No container except the proxies mounts the Docker socket.
- Through each proxy, write calls and reading files or logs are refused.
- Traefik has the same routes as before, also after a proxy restart and a host reboot.
- Netdata shows container names and Homepage shows container status (tested locally if they are disabled on the server).
- The README and `CLAUDE.md` describe the role. The sample playbook needs no entry, because the three roles pull it in.

## Rollback

Check out the previous roles and apply them again: the services get their socket mounts back. No stored data changes.
