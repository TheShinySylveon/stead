# Deploying for several people

> **Shared-server hardening:** Accounts carry roles (`viewer`, `editor`, or
> `admin`; the first account defaults to `admin`). Sliding-window rate limiting
> protects `/api/session` and shared-server writes (set `STEAD_TRUSTED_PROXIES`
> when behind a reverse proxy). Native TLS is available via `--tls-cert` /
> `--tls-key` (or `STEAD_TLS_CERT` / `STEAD_TLS_KEY`). Outbound model requests
> in `--deploy` mode enforce an SSRF metadata guard blocking cloud-metadata
> hosts and link-local IP addresses (including redirects). There are no per-object
> permissions. The cockpit refuses builds by default and blocks remote forge
> writes on a shared server;
> put it behind a reverse proxy with SSO if exposing it to the public internet.
> Read [Trust](trust.md).

Single-user is the default. `stead ui` binds to this computer and does not ask
for a password. Multi-user is a shared server: one process, one index, several
browsers. Each person signs in. The access token is only the bootstrap until
the first account exists.

SQLite stays the index. Do not run two containers against one `state.db`.
The compose file is one service on purpose.

## Choose at first run

Welcome asks:

- **Just me on this computer.** Loopback. No login.
- **Shared team server.** Writes `stead.json` (gitignored) and shows an access
  token once. This window does not open the port. You start Docker yourself.

```bash
python -m stead welcome --title "Team notes" --deployment multi
```

Copy the token, then pull the published image from a directory containing
[`docker-compose.yml`](../docker-compose.yml):

```powershell
$env:STEAD_ACCESS_TOKEN = "the-token"
docker compose pull
docker compose up --no-build
```

```bash
export STEAD_ACCESS_TOKEN="the-token"
docker compose pull
docker compose up --no-build
```

Open `http://127.0.0.1:8765/`. Until an account exists, enter the token. Then
add a person and sign in by name. The session cookie stays in that browser.
Passwords are hashes in the private volume, not in `context/`.

```bash
docker compose exec --user stead stead python -m stead actor add --title "Ada" --kind human
docker compose exec --user stead stead python -m stead account add --name ada --actor actor-ada
```

The password is printed once. `stead account list` never prints it. After
that account exists, the token no longer signs anyone in. You can leave
`STEAD_ACCESS_TOKEN` unset on the next start. The private volume keeps the
hashes.

## Image

The published image is `ghcr.io/theshinysylveon/stead`. `main` pushes `latest`
and the commit sha after the tests pass. Pull requests build the image and
do not push it. The package is public. A pull does not need a token.

```bash
docker compose pull
docker compose up --no-build
```

`docker compose up --build` still builds this checkout. The image sets
`STEAD_DEPLOYMENT=multi` and `STEAD_BIND=0.0.0.0`. Compose mounts separate
volumes for `context/`, `inbox/`, and `private/`, so notes, inbox items, and
account hashes survive container replacement. Hashes are kept in `private/`. `state.db` is recreated if the container is new.
That is safe. The files are the source of truth.

On startup, the entrypoint migrates root-owned files in the `context/`,
`private/`, and `inbox/` mounts without changing file modes, then starts Stead
as the unprivileged `stead` user. This lets existing Compose volumes upgrade
without losing access to their private account file. On a host bind mount, this
also changes ownership of root-owned entries on the host. If you override the
container user, make the mounts writable by that user before starting.
Use `docker compose exec --user stead` for maintenance commands so they do not
create root-owned files.

Do not publish port 8765 to the public internet without a TLS proxy in front.
A sign-in is a password for one actor. It is not a second database.

## Settings

After the first project exists, Settings can switch deployment, rotate the
token, add a sign-in, and add actors (`kind: human` or `kind: agent`).

```bash
python -m stead actor add --title "Ada" --kind human
python -m stead actor add --title "Review bot" --kind agent
python -m stead actor list
python -m stead account add --name ada --actor actor-ada
python -m stead account list
python -m stead account reset --name ada
```

Actors are attribution. An account is the sign-in for one actor on a shared
server. This computer still has no login. Repository or host access is still
the real permission if you also share the files through git.

## What this is not

- Not a second database. Do not replace SQLite for this.
- Not a password manager. Hashes live in the private volume, not in git.
- Not a license to put `state.db` on a network share.
