# BookOrbit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `bookorbit` role that takes over from `booklore`, carry the library over, and switch downloads to it.

**Architecture:** One compose file runs the app and its own PostgreSQL. A `bookorbit_trial` flag keeps books read-only and withholds Transmission downloads until cutover. BookLore stays installed until a later PR.

**Tech Stack:** Ansible (`community.docker`), Docker Compose, BookOrbit 3.13.0, PostgreSQL 18 with pgvector, bash.

**Spec:** `docs/superpowers/specs/2026-12-23-bookorbit-design.md`

## Global Constraints

- Work on a feature branch in the main checkout; no worktrees. The repo is public: no IP addresses, domains, secrets or server details in tracked files.
- **Every apply to the server, and every step marked GATE, needs the owner's explicit approval first.** Plan approval is not approval to apply.
- Playbook runs on the server happen visibly with a log file, as CLAUDE.md describes.
- The repo has no test suite. Test files go in the session scratchpad (`$S` below) and are not committed.
- App image `ghcr.io/bookorbit/bookorbit`, version `3.13.0` (no `v`).
- Database image `pgvector/pgvector`, version `pg18-trixie@sha256:63e9cea029fb69c2afb405eadc3e39e40d0619028d7745d203c04fd3352d3f2d`. Never use a `1.0.0-pg18-trixie` style tag.
- Each image version variable has a `# image:` comment directly above it.
- BookLore stays on v2.2.2 until it is removed.

## Review Focus

1. A secret containing `$`: Compose must pass it on unchanged. (Task 1)
2. BookOrbit enabled with empty secrets or a malformed migration key: the run stops with a clear message before any container starts. (Task 1)
3. A second run: it reports no changes and leaves the PostgreSQL directory's owner alone. (Task 1)
4. A books folder that already exists: its owner and mode stay as they were. (Task 1)
5. A playbook that does not use BookOrbit: the rendered Transmission compose file does not change, so its container is not recreated. (Task 2)

---

### Task 1: The `bookorbit` role

**Files:**
- Create: `roles/bookorbit/defaults/main.yml`, `roles/bookorbit/tasks/main.yml`, `roles/bookorbit/tasks/bookorbit.yml`, `roles/bookorbit/templates/docker-compose.yaml.j2`, `roles/bookorbit/README.md`
- Test (not committed): `$S/bookorbit-test.yml`

**Interfaces:**
- Produces, for later tasks: `bookorbit_enabled`, `bookorbit_trial`, `bookorbit_upload_directory`, `bookorbit_books_directory`, `bookorbit_extra_volumes`, `bookorbit_image_version`, `bookorbit_db_image_version`; containers `bookorbit` and `bookorbit-db`; secrets `bookorbit_db_password`, `bookorbit_jwt_secret`, `bookorbit_setup_token`, `bookorbit_migration_encryption_key`.

- [ ] **Step 1: Write the test playbook.** It applies the role to localhost, with `connection: local` and these vars: `ansible_become: false`, `ansible_python_interpreter: "{{ ansible_playbook_python }}"`, `docker_home: $S/home`, `default_owner`/`default_group` = the local numeric uid/gid, `timezone: UTC`, `ansible_nas_domain: test.local`, `bookorbit_enabled: true`, `bookorbit_trial: true`, `bookorbit_network_name: bookorbit_test_net`, `bookorbit_books_directory: $S/books`, `bookorbit_db_password: 'pa$word1'`, any non-empty JWT secret and setup token, and a 64-hex migration key. Run with `ANSIBLE_ROLES_PATH=<repo>/roles`. Create `$S/books` with mode `0750` and the network `bookorbit_test_net` first.

- [ ] **Step 2: Run it.** Expected: FAIL, role `bookorbit` not found.

- [ ] **Step 3: Write `defaults/main.yml`.**

| Variable | Default |
|---|---|
| `bookorbit_enabled`, `bookorbit_available_externally`, `bookorbit_trial` | `false` |
| `bookorbit_data_directory` | `"{{ docker_home }}/media/bookorbit"` |
| `bookorbit_app_directory` | `<data>/app` |
| `bookorbit_db_directory` | `<data>/postgres` |
| `bookorbit_books_directory` | `<data>/books` |
| `bookorbit_upload_directory` | `<data>/uploads` |
| `bookorbit_compose_file` | `<data>/docker-compose.yaml` |
| `bookorbit_user_id` / `bookorbit_group_id` | `default_owner` / `default_group` |
| `bookorbit_port`, `bookorbit_hostname` | `"6061"`, `"bookorbit"` |
| `bookorbit_image_name`, `bookorbit_image_version` | see Global Constraints |
| `bookorbit_db_image_name`, `bookorbit_db_image_version` | see Global Constraints |
| `bookorbit_container_name`, `bookorbit_db_container_name` | `bookorbit`, `bookorbit-db` |
| `bookorbit_network_name` | `docker_network` |
| `bookorbit_memory`, `bookorbit_cpu` | `2G`, `2` |
| `bookorbit_db_memory`, `bookorbit_db_cpu` | `1G`, `1` |
| `bookorbit_db_name`, `bookorbit_db_user` | `bookorbit`, `bookorbit` |

Add a comment on the database version explaining why the tag starts with the PostgreSQL major version (the update script would otherwise write a jump to 19).

- [ ] **Step 4: Write the tasks.** `tasks/main.yml` imports `bookorbit.yml`. When `bookorbit_enabled | bool`, in order:
  1. `assert` that the DB password, JWT secret and setup token are non-empty and the migration key matches `^[0-9a-fA-F]{64}$`. The `fail_msg` names the four variables, never their values.
  2. Create the data, app and upload directories (`become`, role user/group, `0755`). Do **not** manage `bookorbit_db_directory`.
  3. `stat` the books directory and create it the same way only if it is missing.
  4. Template the compose file with mode `0600` (it holds secrets).
  5. `docker_compose_v2: state: present`.

  Otherwise remove both containers with `community.docker.docker_container: state: absent` in a loop, as the last task in `roles/homeassistant/tasks/homeassistant.yml` does.

- [ ] **Step 5: Write the compose template.** Services `bookorbit` and `bookorbit-db`, per the spec's table and settings. Decisions the spec leaves open:
  - Pass every secret through `| replace('$', '$$')`.
  - App environment: `NODE_ENV=production`, `PORT=3000`, `POSTGRES_HOST=bookorbit-db`, `POSTGRES_PORT=5432`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `JWT_SECRET`, `SETUP_BOOTSTRAP_TOKEN`, `MIGRATION_ENCRYPTION_KEY`, `APP_URL`, `TZ`, `PUID`, `PGID`, `NODE_MAX_OLD_SPACE_SIZE=auto`, `LIBRARY_BROWSE_ROOT=/books`, `BOOK_DOCK_PATH=/bookdock`.
  - Books mount: `"{{ bookorbit_books_directory }}:/books:{{ 'ro' if bookorbit_trial | bool else 'rw' }}"`.
  - App: `init: true`, `read_only: true`, `tmpfs: [/tmp]`, `cap_drop: [ALL]`, `cap_add: [CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID]`, `security_opt: [no-new-privileges:true]`, `stop_grace_period: 30s`, `depends_on` the database with `condition: service_healthy`. The image has its own health check.
  - Database health check: `pg_isready -U <user> -d <db>`, interval 10s, timeout 5s, retries 10, start period 20s.
  - Networks: private network key `internal` (not `internal: true`), shared network external. App on both, database only on the private one.
  - Labels as in `booklore`, port `"3000"`, plus `traefik.docker.network: "{{ bookorbit_network_name }}"`.
  - `restart: unless-stopped` on both; no `logging:`.

- [ ] **Step 6: Run the test playbook, then check.** Expected:
  - The run succeeds. Within 2 minutes `docker inspect -f '{{.State.Health.Status}}'` says `healthy` for both containers, and `curl -fsS localhost:6061/api/v1/health` succeeds.
  - `docker exec bookorbit printenv POSTGRES_PASSWORD` prints `pa$word1`.
  - `docker exec -u "$(id -u)" bookorbit touch /books/x` fails with "Read-only file system"; the same in `/bookdock` succeeds.
  - `stat -c %a $S/books` is still `750`.

- [ ] **Step 7: Run it a second time.** Expected: `changed=0`, and the owner of `$S/home/media/bookorbit/postgres/pgdata` is the same as before.

- [ ] **Step 8: Check the failure cases.** With `-e bookorbit_jwt_secret=` and with `-e bookorbit_migration_encryption_key=abc`: both runs fail at the assert. With `-e '{"bookorbit_enabled": false}'`: both containers are gone, the data directory is still there.

- [ ] **Step 9: Write `roles/bookorbit/README.md`.** Cover: the variables above; generating the secrets with `openssl rand -hex 32`; that the database password is only applied when the database is first created; `bookorbit_trial`; and dump and restore. Use exactly these commands, and run them against the test stack (enable it again first), expecting a healthy app afterwards:

```bash
# before raising bookorbit_image_version
docker exec bookorbit-db pg_dump -U bookorbit -Fc bookorbit > bookorbit.dump
# going back: stop the app, restore, then apply the playbook with the old version
docker stop bookorbit
docker exec bookorbit-db dropdb -U bookorbit --maintenance-db=postgres --force bookorbit
docker exec bookorbit-db createdb -U bookorbit --maintenance-db=postgres bookorbit
docker exec -i bookorbit-db pg_restore -U bookorbit -d bookorbit < bookorbit.dump
```

- [ ] **Step 10: Clean up** the test containers, their private network and `bookorbit_test_net`. PostgreSQL's files belong to another user, so delete `$S/home` through a throwaway container that mounts `$S`.

- [ ] **Step 11: Commit** `roles/bookorbit` as `feat: add bookorbit role`.

### Task 2: Transmission copies downloads to BookOrbit

**Files:**
- Modify: `roles/transmission/files/config/copy-books-calibre-booklore.sh`, `roles/transmission/templates/docker-compose.yaml.j2`
- Test (not committed): `$S/copy-test.sh`

**Interfaces:**
- Consumes: `bookorbit_enabled`, `bookorbit_trial`, `bookorbit_upload_directory`.
- Produces: container variables `BOOKORBIT_ENABLED` (`true`) and `BOOKORBIT_UPLOAD_FOLDER` (`/bookorbit-uploads`).

- [ ] **Step 1: Write `$S/copy-test.sh`.** It runs the script with `TR_TORRENT_DIR=$T/downloads/books`, `BOOK_DOWNLOAD_FOLDER=books` and fresh destination folders, and asserts:
  - `BOOKORBIT_ENABLED=true`, torrent is the file `One Book.epub`: it is in the BookOrbit folder.
  - Same, torrent is the folder `My Book` holding `a b.epub` and `sub/c.epub`: `a b.epub` and `sub/c.epub` are in the BookOrbit folder.
  - `BOOKORBIT_ENABLED` unset, `BOOKLORE_ENABLED=true`, folder torrent: files are in the BookLore folder and the BookOrbit folder is empty.
  - An empty torrent folder: exit code 0, prints "No files to copy".
  - `TR_TORRENT_DIR` outside the books folder: nothing is copied.

- [ ] **Step 2: Run it.** Expected: FAIL on the BookOrbit cases and on the folder torrents.

- [ ] **Step 3: Change the script.** Add a BookOrbit block like BookLore's, with a normalised `bookorbit_enabled_lc`. Replace the broken check with `if [ -n "$(ls -A "$torrent_path")" ]; then`.

- [ ] **Step 4: Run it again.** Expected: all cases pass.

- [ ] **Step 5: Change the compose template.** Wrap the two new environment lines and the volume `{{ bookorbit_upload_directory }}:/bookorbit-uploads` in a condition: `(bookorbit_enabled | default(false) | bool) and not (bookorbit_trial | default(false) | bool)`. The condition's lines must leave no blank lines behind.

- [ ] **Step 6: Compare renders.** Render the template from `main` and from the branch with a small localhost playbook that loads `roles/transmission/defaults/main.yml`. Expected: byte-identical when BookOrbit is undefined, disabled, or in trial; when it is enabled and not in trial, exactly the three new lines are added and `docker compose config -q` accepts the file.

- [ ] **Step 7: Commit** as two commits: `fix: copy book downloads that are folders` (the `ls -A` line) and `feat: copy book downloads to BookOrbit`.

### Task 3: Sample playbook and documentation

**Files:**
- Modify: `playbooks/sample/nassible.yml`, `playbooks/sample/group_vars/all.yml`, `README.md`

- [ ] **Step 1: Sample playbook.** Add `- role: bookorbit` after `sonarr`. In `group_vars/all.yml`, add a BookOrbit block: `bookorbit_enabled: false`, `bookorbit_books_directory: "{{ data_directory }}/books"`, `bookorbit_upload_directory: "{{ downloads_folder }}/bookorbit-upload"`, and a commented `# bookorbit_trial: true` with one line on what it does.
- [ ] **Step 2: README.** Add BookOrbit to the Media list, and the four secrets to the `secrets.yml` example.
- [ ] **Step 3: Verify.** `ansible-playbook nassible.yml --syntax-check` in `playbooks/sample` passes when given an empty temporary `secrets.yml` (delete it afterwards). `scripts/check-image-updates.py` lists both images without an error, and shows no `pg19` tag under "newer, same line".
- [ ] **Step 4: Commit** as `docs: add bookorbit to the sample playbook and README`.

### Task 4: Trial on the server

Changes only gitignored files in the owner's playbook directory, plus the server.

- [ ] **Step 1 (owner):** unlock the vault if needed and add the four secrets with `ansible-vault edit secrets.yml`. The owner does this, so the values never appear in the session.
- [ ] **Step 2: Configure.** Add the `bookorbit` role after `booklore`. In `group_vars/all.yml`, set `bookorbit_enabled: true`, `bookorbit_trial: true`, `bookorbit_available_externally` as BookLore has it, the books directory BookLore uses, a new drop folder next to BookLore's, both image versions in the "Image versions" block, and `bookorbit_extra_volumes: ["{{ booklore_config_directory }}:/booklore-data:ro"]`.
- [ ] **Step 3: Dry run** of `only-bookorbit.yml` (role `bookorbit` only): `--syntax-check`, then `--check --diff`. Also dry-run `transmission` and confirm the only change is the copy script. Check that port 6061 is free and that the server has 3 GB of memory to spare.
- [ ] **Step 4: GATE.** Show the dry run and ask to apply `bookorbit` and `transmission`.
- [ ] **Step 5: Apply and check.** Both containers healthy; the page answers through Traefik; writing to `/books` in the container fails; BookLore still answers; a second run reports `changed=0`.
- [ ] **Step 6: GATE.** Ask to push the branch and open the PR (refers to #14, does not close it).

Rollback: set `bookorbit_enabled: false` and apply. BookLore is unaffected.

### Task 5: Import and cutover

- [ ] **Step 1: GATE.** Ask to dump BookLore's database with `mariadb-dump` to a file on the server, readable only by the Ansible user. Check that the dump is not empty and ends with "Dump completed".
- [ ] **Step 2 (owner, in the browser):** follow "Moving over" steps 2 and 3 in the spec. Turn off automatic file writing and renaming in every library.
- [ ] **Step 3: Check the import with the owner.** Every BookLore book is matched or explained; spot-check covers, progress, bookmarks and collections for each user. Reading continues in BookLore.
- [ ] **Step 4: GATE.** When the owner wants to switch: everyone stops reading in BookLore, Step 1's dump is repeated, and the owner repeats the dry run and import.
- [ ] **Step 5: Configure the cutover.** `booklore_enabled: false`, `bookorbit_trial: false`, remove `bookorbit_extra_volumes`. Dry-run `booklore`, `bookorbit` and `transmission`.
- [ ] **Step 6: GATE.** Show the dry run and ask to apply those three roles.
- [ ] **Step 7: Check.** The `booklore` container is gone and its data is still there; BookOrbit is healthy; a finished book download shows up in the Library Dock and can be filed. The owner points reading devices to the new address.

Rollback: set `booklore_enabled: true` and `bookorbit_trial: true`, then apply the three roles.

### Later, in its own PR

Removing the `booklore` role (spec, "Moving over" step 6) starts only when the owner asks for it, and closes #14.
