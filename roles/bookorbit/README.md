# bookorbit

Runs [BookOrbit](https://bookorbit.app), the successor of BookLore, with its own PostgreSQL database.

## Requirements

- **CPU:** the server must support `x86-64-v2` (`grep -m1 -o sse4_2 /proc/cpuinfo` prints `sse4_2`).
  Otherwise the app restarts in a loop with "Unsupported CPU". In a virtual machine, pass the host's
  CPU through instead of using the default virtual CPU.
- **Drop folder on NFS:** if the share does not let root write (`root_squash`), the role cannot create
  `bookorbit_upload_directory`. Create it first, as the role's user, with mode `0775`.

## Settings

All variables are in `defaults/main.yml`. The ones you will usually set:

- `bookorbit_enabled`: install and run it. When `false`, the containers are removed and the data stays.
- `bookorbit_books_directory`: your library, mounted at `/books`.
- `bookorbit_upload_directory`: drop folder for new books (BookOrbit's Library Dock). It must not
  contain, or sit inside, the books directory.
- `bookorbit_available_externally`: publish it through Traefik.
- `bookorbit_extra_volumes`: optional list of extra mounts.
- `bookorbit_trial`: set to `true` while another app still manages the same books. The books are then
  mounted read-only, and Transmission does not copy downloads to BookOrbit.

## Secrets

Put these in `secrets.yml`. Generate each one with `openssl rand -hex 32`:

- `bookorbit_db_password`: only applied when the database is first created.
- `bookorbit_jwt_secret`
- `bookorbit_setup_token`: needed once, to create the first admin in the browser.
- `bookorbit_migration_encryption_key`: must be exactly 64 hex characters.

## Updating

BookOrbit changes its database when it starts, so an older version may not run on it afterwards.
Dump the database before you raise `bookorbit_image_version`:

```bash
docker exec bookorbit-db pg_dump -U bookorbit -Fc bookorbit > bookorbit.dump
```

To go back, stop the app, restore the dump, then apply the playbook with the old version:

```bash
docker stop bookorbit
docker exec bookorbit-db dropdb -U bookorbit --maintenance-db=postgres --force bookorbit
docker exec bookorbit-db createdb -U bookorbit --maintenance-db=postgres bookorbit
docker exec -i bookorbit-db pg_restore -U bookorbit -d bookorbit < bookorbit.dump
```
