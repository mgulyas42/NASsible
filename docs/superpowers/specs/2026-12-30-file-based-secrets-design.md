# File-based secrets: design

Issue: #25. Status: approved.

## Intent

Containers read their secrets from files (Docker Compose secrets) instead of
environment variables, so secrets no longer appear in `docker inspect` or in
the rendered compose files. Ansible Vault stays the source.

## Scope

- In: mariadb, nextcloud, photoprism, transmission, bookorbit (app and
  database), the `sample_service` pattern, README and CLAUDE.md.
- Out: cloudflare (later, so #25 stays open), other roles, encrypting the files
  on the host, changing any password.

## Approaches

1. **Each role writes its own secret files (chosen).** Repeats two tasks per
   role, but keeps roles self-contained like the rest of the repo.
2. A shared helper role. Less repetition, but every role would depend on it.
3. Docker Swarm secrets. Encrypted, but needs Swarm.

## Design

- Each role defines `<role>_secrets_directory` and a `<role>_secrets` list of
  `name`/`value`. The folder is `0700`, the files `0600`, owned by the role's
  user, written without a trailing newline and with `no_log: true`.
- The compose template lists the files under `secrets:` and points the image's
  `_FILE` variables (`FILE__` for linuxserver) at `/run/secrets/<name>`.
- When a secret file changes, the role recreates the containers. Compose does
  not notice changed file content, and a replaced file keeps its old content in
  a running container.
- Nextcloud also gets the database name and user as files: its automatic setup
  accepts `_FILE` values only for all three together.
- MariaDB's `init.sql` keeps the database users' passwords, but is readable only
  by the image's database user (uid 999). It runs only for a new database.
- Transmission's `settings.json` keeps the password hash, because Transmission
  stores it there. Its tasks no longer print a diff.

## Risks

- `$` in a compose value is interpolated, in a file it is not. The value in use
  is compared with the new file before applying.
- The first `--diff` after the change prints the old values as removed lines, so
  the first dry run is made without it.

## Rollback

Check out the previous version of the roles and apply them again. No password
or stored data changes.
