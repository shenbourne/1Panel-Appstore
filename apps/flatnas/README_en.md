# FlatNas

A self-hosted NAS dashboard and start page with grouped bookmarks, draggable widgets, file transfers, music, wallpapers and Docker management.

## Source and versions

Upstream and deployment documentation: https://github.com/Garry-QD/FlatNas
Official image: https://hub.docker.com/r/qdnas/flatnas

The catalog follows stable image tags and pins the manifest digest. Directories use the upstream major.minor series; patch updates replace the same directory. See each series' `release.json` for the exact version, digest and supported platforms. This package targets Linux amd64 / arm64. Logo: upstream `frontend/public/favicon.ico`, converted to a 180×180 PNG.

## Installation

Default HTTP port: **23000**, mapped to container port 3000. The host bind IPv4 address defaults to `0.0.0.0`; use `127.0.0.1` for a host-only reverse proxy. Open `http://HOST:23000` after installation. Upstream documents the initial password as `admin`; change it in settings after first login. Data is initialized by the application.

The host Docker Socket is not mounted by default, so Docker management is unavailable until explicitly configured. Navigation, file and media features are unaffected. If required, review the permissions, add the Socket mount to the installation Compose following upstream documentation, and enable Docker management in the application settings. This grants control over the host Docker daemon. Avoid using its automatic updater to manage 1Panel-owned containers.

## Persistence

Relative to the 1Panel installation directory, `./data`, `./doc`, `./music`, `./PC` and `./APP` map to the corresponding directories under `/app/server/`. They store configuration/users/secrets, transferred files, music, desktop wallpapers and mobile wallpapers respectively. Stop the application and back up all five directories with Compose and `.env` before migrating or restoring. The Docker Socket is not a data backup.

## Validation

The digest-pinned official `1.2.6` image was started on a disposable GitHub Linux amd64 Docker runner. Its root HTTP endpoint returned HTML and persistent data was initialized. Manifest metadata confirms amd64 / arm64 support. Catalog structure, forms, Compose and publication logic are checked by CI. Full installation on a real 1Panel or ARM host and all widget features remain unverified.
