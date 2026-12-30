# Seerr replaces Jellyseerr

**Why:** Seerr is the successor of Jellyseerr and gets the security fixes. The image is also about a third of the size.

**Goal:** the switch needs no manual work: requests, watchlist, users, sign-ins, settings and the API key carry over, on the same port.

**Not included:** the `overseerr` role, a PostgreSQL database.

## Approaches

1. **New `seerr` role that copies Jellyseerr's data (chosen).** The old data stays unchanged, so going back is simple.
2. Seerr directly on Jellyseerr's folder. Less code, but the upgrade changes the only copy, and Jellyseerr cannot read it afterwards.
3. Only change the image in the `jellyseerr` role. Smallest change, with the same drawback and a misleading name.

## Design

- Seerr upgrades a Jellyseerr database itself when it first starts. The role only has to supply the data.
- Order: pull the image, remove the Jellyseerr container, copy `db` and then `settings.json`, start Seerr and wait until it is healthy.
- It copies only when Seerr has no `settings.json`. That file is copied last, so an interrupted copy is repeated.
- The container runs as the service user without capabilities, and starts `node` directly instead of through `npm`, which would stay in memory.
- The config folder is `0700`, because the settings hold API keys.
