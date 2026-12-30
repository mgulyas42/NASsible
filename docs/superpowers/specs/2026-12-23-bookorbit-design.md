# Replace BookLore with BookOrbit

Issue: [#14](https://github.com/mgulyas42/NASsible/issues/14)

## Why

BookLore is in maintenance mode, and its authors name BookOrbit as the official successor.
The purpose is to stay on maintained software with a like-for-like swap.

## Goals

- A `bookorbit` role that follows the repo's role pattern and replaces `booklore`.
- The library carries over: metadata, covers, users' reading status and progress, bookmarks,
  annotations and collections.
- Finished book downloads from Transmission still reach the book app's drop folder.
- BookLore can be switched back on until the owner is satisfied with BookOrbit.

## Non-goals

- BookOrbit's new features: read-aloud, text-to-speech, AI, book requests, OIDC, email.
- A shared PostgreSQL role, or any backup task in the role: existing backups outside this repo cover
  the service directories (owner's decision).
- Changes to the `calibre` role.
- What BookOrbit's importer leaves out: PDF annotations, book notes, Kobo device state, comic
  metadata and reader preferences. It also skips Magic Shelves; the owner confirmed none are used.

## This would be a failure

- Book files changed or lost during the trial.
- Reading data lost with no way back.
- An automatic image update that moves PostgreSQL to a new major version.

## Approaches

- **A. PostgreSQL inside the `bookorbit` role (chosen by the owner).** One compose file runs the app
  and its database, as upstream does. The database version follows the app's needs and removal is
  clean. A later service that needs PostgreSQL gets its own copy.
- **B. A shared `postgres` role**, like `mariadb`. Reusable, but nothing else uses PostgreSQL today,
  and one upgrade could affect several services.

Ruled out: starting fresh (loses reading data), and staying on BookLore from its new image address
(maintenance mode only).

## Design

### The `bookorbit` role

Two containers in one compose file. Variables use the `bookorbit_` prefix; default is disabled.

| | App | Database |
|---|---|---|
| Container | `bookorbit` | `bookorbit-db` |
| Image | `ghcr.io/bookorbit/bookorbit`, `3.13.0` (tags have no `v`) | `pgvector/pgvector`, `pg18-trixie@sha256:<digest>` |
| Networks | shared `docker_network` + private compose network | private compose network only |
| Host port | `6061` to container `3000` | none |
| Memory / CPU limit | 2 GB / 2 | 1 GB / 1 |
| Data | `<data dir>/app` at `/data` | `<data dir>/postgres` at `/var/lib/postgresql/data`, with `PGDATA=/var/lib/postgresql/data/pgdata` |

- **Database tag:** keep the `pg18-trixie@sha256:` form. With a tag such as `1.0.0-pg18-trixie`,
  `scripts/check-image-updates.py` would treat `1.0.0-pg19-trixie` as a same-line update and write
  it, and PostgreSQL 19 cannot open an 18 data directory.
- **Ownership:** the PostgreSQL image sets the owner of its own data directory. The role must not
  set owner or mode on that directory, or each run would undo it.
- **App settings:** `PUID`/`PGID` from the role's user and group IDs, `TZ`,
  `APP_URL=https://<bookorbit_hostname>.<ansible_nas_domain>`, `POSTGRES_*`,
  `NODE_MAX_OLD_SPACE_SIZE=auto`, `LIBRARY_BROWSE_ROOT=/books`, `BOOK_DOCK_PATH=/bookdock`.
- **Hardening and health:** keep upstream's read-only root filesystem, `/tmp` tmpfs, dropped
  capabilities, `no-new-privileges` and database health check. The app starts once the database is healthy.
- **Traefik:** the usual labels, plus `traefik.docker.network`, because the app is on two networks.
- **Books:** `bookorbit_books_directory` is mounted at `/books`, the path BookLore uses, so the
  importer can match books by path.
- **Drop folder:** `bookorbit_upload_directory` is mounted at `/bookdock`. It must be separate from
  BookLore's drop folder and must not contain, or sit inside, the books folder. The role creates it
  with the role's user and group, because BookOrbit only repairs ownership under `/data`.
- `bookorbit_extra_volumes` works as in other roles.
- **When disabled:** both containers are removed; data stays on disk.

New secrets: `bookorbit_db_password`, `bookorbit_jwt_secret`, `bookorbit_setup_token`,
`bookorbit_migration_encryption_key` (exactly 64 hex characters).

### Trial switch

`bookorbit_trial` (default `false`). When `true`:

- `/books` is mounted read-only, which BookOrbit's documentation recommends when another catalog
  server reads the same files.
- Transmission does not copy downloads to BookOrbit.

### Transmission

- The finished-download script gains BookOrbit as a destination, active when `bookorbit_enabled` is
  true and `bookorbit_trial` is false. BookLore's copy already stops when `booklore_enabled` is false.
- The `transmission` role supplies fallbacks for the new variables, so playbooks without BookOrbit
  keep working.
- Fix an existing bug in the same script: wrong quoting in its `ls -A` check means a download that
  is a folder is never copied, only single files.
- The script keeps its file name until the `booklore` role is removed.

### Other files

Sample playbook and its `group_vars`, README feature list and secrets list, and the role lists.
BookLore has no Homepage entry, so none is added.

## Moving over

1. **Trial.** Enable BookOrbit with `bookorbit_trial: true`; BookLore keeps running and stays on
   v2.2.2, the version the importer was tested with. Through `bookorbit_extra_volumes`, temporarily
   mount `booklore_config_directory` (the folder that contains `images/`) read-only at
   `/booklore-data`, so covers can be imported.
2. **Set up (owner, in the browser).** Create the admin with the setup token, create the other users,
   create a library for each BookLore library, and wait for the scan. In each library, turn off
   writing metadata to files and renaming files.
3. **Import.** Take a dump of BookLore's database first. Then use Settings > Maintenance > Import:
   host `mariadb`, BookLore's database credentials, media root `/booklore-data`. Do the dry run,
   review unmatched and duplicate books, then start it.
4. **Check** (see below). Until cutover, people keep reading in BookLore, and reading devices stay
   connected to it (owner's decision). BookOrbit is only for looking around: a repeated import
   replaces its progress, bookmarks, ratings, web annotations and imported collections with
   BookLore's, and overwrites metadata edits.
5. **Cutover.** Ask everyone to stop reading in BookLore, then repeat the dry run and the import to
   pick up the latest progress. Then set `booklore_enabled: false` and `bookorbit_trial: false`, and remove the temporary
   mount. Point reading devices and apps (OPDS, KOReader, Kobo) to the new address.
6. **Removal**, in a later PR and only when the owner says so: the `booklore` role, its secret, its
   database entries in `mariadb`'s init script, its Transmission settings. Deleting the old data and
   database on the server is a separate step that needs its own approval.

**Rollback.** Before cutover: disable BookOrbit; BookLore was never changed. After cutover: set
`booklore_enabled: true` and `bookorbit_trial: true`. Progress made in BookOrbit since then does not
go back to BookLore. Automatic writing and renaming stay off until BookLore is removed, so its
file paths remain valid.

## App updates after cutover

BookOrbit changes its database at startup, so going back to an older image may not work. Before
raising `bookorbit_image_version`, dump the database with `pg_dump` from the `bookorbit-db`
container. To undo an update, restore that dump together with the old version. The role's README
documents both commands. The dump also covers the case where the existing backups copy files while
PostgreSQL is running, since such a copy may not be restorable.

## Checks

- `--syntax-check`, then `--check --diff`, before each apply. Each apply needs the owner's approval.
- Both containers are healthy; the page opens through Traefik and login works.
- During the trial, writing to `/books` from inside the app container fails.
- Import report: every BookLore book is matched, or its absence is explained. Spot-check covers,
  progress, bookmarks and collections for each user.
- The copy script, run locally: a single file, a folder, and names with spaces reach the right folder.
- After cutover: a finished book download appears in BookOrbit's Library Dock and can be filed.
- `scripts/check-image-updates.py` lists both images without errors.
- A second playbook run reports no changes for `bookorbit`.

## Left to the builder

Task layout, variable names not given here, health check timings, and how the work is split into
commits. Adding the role with the Transmission change is one PR; removing BookLore is another.
