# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

NASsible is a set of Ansible roles that deploy self-hosted services as Docker Compose stacks onto an Ubuntu home server. It is derived from [ansible-nas](https://github.com/davestephens/ansible-nas), which is why some variables keep that name (e.g. `ansible_nas_domain`). There is no build step and no test suite; "running" the project means applying a playbook to the server.

## Commands

All playbook commands run from inside a playbook directory, because `ansible.cfg` there sets `inventory = ./inventory` and `roles_path = ../../roles`.

```bash
ansible-galaxy role install -r requirements.yml --force          # geerlingguy.docker
ansible-galaxy collection install -r requirements.yml --upgrade  # community.docker/general
cd playbooks/<name>
ansible-playbook nassible.yml                        # apply
ansible-playbook nassible.yml --syntax-check         # cheapest validation
ansible-playbook nassible.yml --check --diff         # dry run: shows template drift against the server
ansible-vault edit secrets.yml
```

These run without prompts: SSH uses a key, the sudo password is `ansible_become_password` in `secrets.yml`, and `ansible.cfg` sets `vault_password_file = ../../vault-pass.sh`, which reads the vault password from the macOS Keychain (service `nassible-vault`) or, on Linux, from the kernel keyring. That keyring is memory only: after a reboot the user must run `./vault-pass.sh unlock [hours]` from the repo root in their own terminal (it prompts), and `./vault-pass.sh lock` forgets the password. If a run fails with "vault is locked", ask the user to unlock; never write the password to a file. A playbook without that setup needs `-k -K --ask-vault-pass`, and those prompts need the user's terminal, not Claude's shell. The `--diff` output contains rendered secrets.

Collections install into `~/.ansible/collections`, which takes precedence over the ones bundled with Homebrew's `ansible`, so they must be upgraded there too. `ansible.cfg` sets `inject_facts_as_vars = False` (the ansible-core 2.24 default): read facts as `ansible_facts['default_ipv4']['address']`, never `ansible_default_ipv4`.

Roles have no tags. To apply a single service, temporarily trim (or comment out) the `roles:` list in the playbook rather than using `--tags`.

## Image versions

Every image is pinned; no template uses `latest`. Each version sits in the role's `defaults/main.yml`, marked with the image it belongs to:

```yaml
# image: linuxserver/jackett
jackett_image_version: "v0.22.1391-ls672"
```

The role default is the shared, public version. The server's own versions live in the gitignored `playbooks/nas_vm/group_vars/all.yml` ("Image versions" block) and override it; the repo is public, so what the server runs stays out of git. Updates go there first, and a version is copied to the role default only once it has run well.

- `scripts/check-image-updates.py` lists, per image, what the server runs, the newest version in the same major line, and any major upgrade. It queries Docker Hub and ghcr.io anonymously and takes about a minute. Calendar versions (2026.4.1) and date tags (251130) count as one line.
- `--write playbooks/nas_vm/group_vars/all.yml` raises the server's versions within their major line; `--write roles` does the same to the shared role defaults. Major upgrades are never written, only listed. After `--write` on the server's file, apply the playbook visibly (see below) and check the services.
- `.github/workflows/image-updates.yml` runs `--write roles` every Monday and opens or refreshes one pull request (`bump/image-versions`) through `peter-evans/create-pull-request`, with the GitHub-provided token and signed commits. It needs the repo setting that lets GitHub Actions create pull requests. Merge it once the versions have run well on the server.
- Images without a version number are pinned as `latest@sha256:<digest>` (Netdata nightly, Thread border router); the script reports a newer build. Official images that get rebuilt under the same version (MariaDB, Mosquitto, Nextcloud) are pinned as `<version>@sha256:<digest>`.
- Nextcloud upgrades only one major version at a time. MariaDB stays on the 10.11 LTS line.
- A new image needs a `# image:` comment above its version variable, and its template must use `{{ <role>_image_name }}:{{ <role>_image_version }}`.

## Running Ansible so the user can see it

The user wants to see every playbook run Claude makes, dry runs included:

- Start `ansible-playbook` in a tab of the user's Terminal panel (`run_in_terminal`), never only in Claude's own shell. Name the tab after what runs, e.g. `ansible: logging (check)`.
- Send the output to a log file as well: `mkdir -p logs && ansible-playbook <playbook> [flags] 2>&1 | tee logs/$(date +%Y%m%d-%H%M%S)-<what>.log`, run from the playbook directory. `logs/` sits inside the gitignored playbook directory, so the logs (which can contain secrets from `--diff`) never reach git.
- For a run of only some roles, write the trimmed playbook into the playbook directory as `only-<roles>.yml` (also gitignored), not into a temp folder, so the user can see what ran. It needs the absolute path to `secrets.yml` in `vars_files` only if it lives elsewhere.
- Wait for `PLAY RECAP` to appear in the log file, then read the log, not the terminal, to check the result.
- In the reply, summarise: the `PLAY RECAP` line, every task that reported `changed` (with its item), every `failed`/`fatal` task with its message, and links to the Terminal tab and the log file. Don't paste `--diff` hunks that show secret values.

One-off read-only `ansible -m shell` queries can stay in Claude's shell; show their relevant output in the reply.

## Development workflow (Superpowers)

`.claude/settings.json` enables the `superpowers` plugin for this project. These rules take precedence over its skills:

- Use brainstorming, a design doc and a written plan for new services and for changes to networking, backups or stored data. Skip them for version bumps, single settings and small fixes: branch, dry run, apply, PR.
- Don't create git worktrees. `playbooks/nas_vm` is gitignored, so a worktree would lack the inventory, settings and secrets. Work on a feature branch in the main checkout.
- There is no test suite, so test-driven development does not apply to roles and playbooks. Verify with `--syntax-check`, then `--check --diff`, then check the affected services after applying. Every plan names these checks and how to roll back.
- Never apply a playbook to the server without the user's approval; approval of a design or plan is not approval to apply.
- Designs go to `docs/superpowers/specs/` and plans to `docs/superpowers/plans/`. The repo is public: no IP addresses, domains, secrets, or details of what the server runs in them.

## Layout and how the pieces fit

- `playbooks/sample/` is the only tracked playbook. `.gitignore` ignores every other `playbooks/*` directory, so a real deployment (e.g. `playbooks/nas_vm/`) lives untracked in the same tree with its own `inventory`, `group_vars/all.yml` and vault-encrypted `secrets.yml`. Never commit those.
- `nassible.yml` loads `secrets.yml` via `vars_files` and lists roles in order. `secrets.yml` must define every secret variable any role references (empty strings are fine for disabled services); the README lists them.
- `group_vars/all.yml` is where everything is configured: global paths (`docker_home`, `data_directory`, `downloads_folder`, ...), `default_owner`/`default_group`, `timezone`, `ansible_nas_domain`, and per-role `<role>_enabled` flags and overrides. Role `defaults/main.yml` values are the fallback. Note that most roles default `<role>_enabled: false`.
- The `logging` role runs right after `docker` and before any service: it points Docker's default log driver at journald (`/etc/docker/daemon.json`), sets journald's age and size limits, and recreates running containers that still use another driver. Service compose templates should not set their own `logging:`.
- The `dotfiles` role renders templates listed in `dotfiles_templates` into the Ansible user's home directory (backup kept on change). Each playbook passes its own `templates/bashrc.j2`; the sample's is Ubuntu's default `.bashrc` plus a short `docker ps` table and an `ifconfig` that hides Docker's veth interfaces. Edit the template, not the file on the server.
- The `docker_cleanup` role runs last: it removes tags no container refers to (leftover `latest` next to a pinned version) and image IDs no container uses (old versions left by updates), so `docker images` lists only what runs and the VM disk does not fill up after each update. Images run by digest get a local name after their pinned tag, so they do not show as `<none>`. It never drops the last name of an image in use (that name carries the digest a container may run by) and fails if any container's image reference stops resolving. Check runs skip it. Do not use `docker image prune -a` here: on Docker 27 it strips the tag a running container refers to when its image has a second tag, and the next run recreates that container.
- The `docker` role must run first (after `geerlingguy.docker`): it creates base directories, installs Python docker modules, and **creates the shared bridge networks** (`calibre_network_name`, `homepage_network_name`, `grafana_network_name`, ...). Service compose files attach to these as external networks, so a new role that needs a new network must have it added to that loop in `roles/docker/tasks/main.yml`.

## Role pattern

Every service role follows the same shape, with `roles/sample_service/` as the template to copy:

- `defaults/main.yml`: all variables prefixed with the role name (`<role>_enabled`, `<role>_data_directory` under `{{ docker_home }}`, `<role>_user_id`/`_group_id`, `<role>_compose_file`, image name/version, container name, network name, and often `<role>_memory`/`<role>_cpu` limits).
- `tasks/main.yml` just does `import_tasks: <role>.yml`.
- `tasks/<role>.yml` has two blocks: when enabled, create directories (with `become: true`), template `docker-compose.yaml.j2` into the data directory, and `community.docker.docker_compose_v2: state: present`. When disabled, it stops/removes the container. Both `when: x_enabled is true` and `when: x_enabled | bool` appear across roles; prefer `| bool`, since it also handles string values.
- `templates/docker-compose.yaml.j2`: the compose file. Many roles support an optional `<role>_extra_volumes` list rendered with a Jinja loop.
- Traefik exposure is done through container labels in the compose template (`traefik.enable: "{{ <role>_available_externally | string }}"`, a `Host(\`{{ <role>_hostname }}.{{ ansible_nas_domain }}\`)` rule, the service port). Traefik uses a self-signed cert; see `SELF_SIGNED_CERT.md`.
- Secrets reach containers as files, never as environment values or command arguments: `<role>_secrets` (a list of `name`/`value`) is written to `<role>_secrets_directory` (`0700`, files `0600`, `no_log`), listed under `secrets:` in the compose template and read from `/run/secrets/<name>` through the image's `_FILE` variable (`FILE__` prefix for linuxserver images). Register the task that writes the files and set `recreate: always` when it changed, because Compose does not notice new file content. Not converted yet: cloudflare, calibre, duckdns.
- No service mounts `/var/run/docker.sock`: that amounts to root on the server, also with `:ro`. The `docker_socket_proxy` role runs one filtered proxy per enabled service that needs Docker, reachable only through a socket file. The `traefik`, `netdata` and `homepage` roles pull it in through `meta/main.yml`, so it is not listed in a playbook. For a new service, add an entry with the exact read calls to `docker_socket_proxy_clients`, add the dependency, and mount `{{ docker_socket_proxy_directory }}/<name>` at `{{ docker_socket_proxy_mount }}`. Never allow `containers/.*`: it includes reading files, secrets too, from other containers.
- Homepage (`roles/homepage/templates/*.yaml`) is a separate dashboard config. A new service will not appear there unless it is added to `services.yaml`.

When adding a role, also add it to `playbooks/sample/nassible.yml`, its settings to `playbooks/sample/group_vars/all.yml`, any secrets to the README's `secrets.yml` list, and the service to the README feature list.

## Untracked helper scripts at repo root

`jelly_retention.py` and `transmission_cleanup.py` are standalone Python (`requests`) scripts run manually from a workstation against the services' HTTP APIs (Jellyfin, Seerr, Radarr, Sonarr, Transmission). They are not invoked by any role. Their API keys and Transmission credentials are read from environment variables, falling back to a gitignored `.env` next to the scripts (template: `.env.example`); don't put secrets back into the code. Library files and torrent payloads are hardlinks on the same filesystem, so deleting via only one of these scripts frees no disk space. Space is reclaimed only when both the library entry and the torrent data are gone.
