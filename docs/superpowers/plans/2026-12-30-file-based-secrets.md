# File-based Secrets Implementation Plan

**Goal:** mariadb, nextcloud, photoprism, transmission and bookorbit read their secrets from files.

**Architecture:** each role writes `<role>_secrets` to `<role>_secrets_directory` and lists the files as Compose secrets. A changed file recreates the containers.

**Spec:** `docs/superpowers/specs/2026-12-30-file-based-secrets-design.md`

## Global Constraints

- Folder `0700`, files `0600`, `no_log: true`, no trailing newline.
- No password changes. Cloudflare is out of scope.
- Never print a secret value; the first dry run is made without `--diff`.
- Nothing is applied without the user's approval.

## Review Focus

- Dry run before the secrets folder exists: must pass.
- Password with `$`, quotes, spaces or only digits: the file holds it exactly.
- Only a secret changes: the containers are recreated.
- Second run without changes: nothing changes.
- New MariaDB database: `init.sql` (`0400`, uid 999) is readable and runs.

## Tasks

- [x] **1. Roles.** Per role: defaults (`_secrets_directory`, `_secrets`), tasks (folder, files, `recreate`), compose template (`_FILE`/`FILE__` variables, `secrets:`). mariadb: `init.sql` ownership. transmission: `diff: false` on the settings tasks.
- [x] **2. Pattern and docs.** `sample_service`, README, CLAUDE.md.
- [x] **3. Local checks.** `--syntax-check`; render every template and run `docker compose config -q`; the Review Focus cases against throwaway folders and containers.
- [x] **4. Server checks.** Compare the hash of each value in use with the new file's value; `--check` without `--diff`.
- [ ] **5. Apply, after approval.** mariadb first, then the others. Check: containers healthy, logins to the database work, no secret in `docker inspect`, a second run changes nothing, `--check --diff` prints no secret.

**Rollback:** check out the previous roles and apply them again.
