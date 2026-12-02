# Deploying for several people

> **Shared-server hardening:** Accounts carry roles (`viewer`, `editor`, or
> `admin`; the first account defaults to `admin`) and optional per-repo ACLs
> (`allowed_repos` via `stead account repos`). Sessions persist in SQLite
> (`state.db`, SHA-256 cookie digests only) with sliding expiry, per-session
> CSRF tokens, and `SameSite=Strict` cookies. HTML responses use per-response
> CSP nonces (`'nonce-...'`) with no `'unsafe-inline'` scripts; `POST` routes
> verify `Origin`/`Referer` and accept `STEAD_ALLOWED_HOSTS`. Sliding-window
> rate limiting protects `/api/session` and shared-server reads/writes (set
> `STEAD_TRUSTED_PROXIES` when behind a reverse proxy for `X-Forwarded-For`,
> `X-Forwarded-Proto: https` HSTS/`Secure` cookies, and optional
> `STEAD_SSO_HEADER`). All shared-server `POST` mutations append to
> `private/audit.jsonl` (`stead audit list`). Native TLS is available via
> `--tls-cert` / `--tls-key` (or `STEAD_TLS_CERT` / `STEAD_TLS_KEY`). Outbound
> model requests in `--deploy` mode enforce a DNS-resolving SSRF guard blocking
> cloud-metadata hosts, private/link-local IPs, and unsafe redirects. There are
> no per-object permissions. The cockpit refuses builds by default and blocks
> remote forge writes on a shared server; put it behind a TLS reverse proxy with
> SSO if exposing it to the public internet. Read [Trust](trust.md).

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

The published image is `ghcr.io/theshinysylveon/stead`, built from a
digest-pinned `python:3.12-slim` base without baking any local `context/` or
`inbox/` data into the image. `main` pushes `latest` and the commit SHA after
tests pass; `v*` release tags push multi-arch (`linux/amd64`, `linux/arm64`)
semver tags (`vX.Y.Z`, `X.Y.Z`, `X.Y`, and `latest` for non-prereleases). Pull
requests build the image and do not push it. The package is public; a pull does
not need a token. The container exposes an unauthenticated `GET /healthz` probe
wired into the image `HEALTHCHECK` (returning `200 OK` with version and
`deployment` mode).

```bash
docker compose pull
docker compose up --no-build
```

`docker compose up --build` still builds this checkout. The image sets
`STEAD_DEPLOYMENT=multi` and `STEAD_BIND=0.0.0.0`. Compose mounts separate
volumes for `context/`, `inbox/`, and `private/`, so notes, inbox items,
account hashes, and `private/audit.jsonl` survive container replacement.
`state.db` (including persisted sessions) is recreated cleanly if the container
is new; the markdown files remain the source of truth.

On startup, the entrypoint migrates root-owned files in the `context/`,
`private/`, and `inbox/` mounts without changing file modes, then starts Stead
as the unprivileged `stead` user. This lets existing Compose volumes upgrade
without losing access to their private account file. On a host bind mount, this
also changes ownership of root-owned entries on the host. If you override the
container user, make the mounts writable by that user before starting.
Use `docker compose exec --user stead` for maintenance commands so they do not
create root-owned files.

Do not publish port 8765 to the public internet without a TLS proxy in front
(or native `--tls-cert` / `--tls-key`). When behind a reverse proxy, configure:

- `STEAD_TRUSTED_PROXIES` — comma-separated proxy IPs/CIDRs trusted for
  `X-Forwarded-For`, `X-Forwarded-Proto: https` (enables `Secure` cookies and
  HSTS), and optional SSO headers.
- `STEAD_ALLOWED_HOSTS` — comma-separated `Host` header allowlist.
- `STEAD_SSO_HEADER` — optional reverse-proxy authenticated-user header (only
  honored from a trusted proxy and matched against an existing enabled account).

## Settings & account lifecycle

After the first project exists, Settings → **Server & People** (and the CLI)
can switch deployment mode, rotate the bootstrap token, manage actors
(`kind: human` or `kind: agent`), manage accounts, inspect/revoke active
sessions, scope per-repo ACLs, and view the mutation audit log:

```bash
python -m stead actor add --title "Ada" --kind human
python -m stead actor add --title "Review bot" --kind agent
python -m stead actor list
python -m stead account add --name ada --actor actor-ada --role editor
python -m stead account list
python -m stead account role --name ada --role admin
python -m stead account repos --name ada --repos repo-acme-api,repo-acme-web
python -m stead account repos --name ada --all
python -m stead account disable --name ada
python -m stead account disable --name ada --enable
python -m stead account password --name ada
python -m stead account reset --name ada
python -m stead account sessions --json
python -m stead account sessions --revoke <prefix>
python -m stead account sessions --revoke-all
python -m stead account delete --name ada
python -m stead audit list --limit 50
```

Role changes, password resets/changes, disabling, or deleting an account
immediately revoke that account's persisted sessions. Actors are attribution;
on a shared server, accounts enforce roles and optional per-repo ACLs. This
computer still has no login. Repository or host access remains the boundary if
you also share the files through git.

## What this is not

- Not a second database. Do not replace SQLite for this.
- Not a password manager. Hashes live in the private volume, not in git.
- Not a license to put `state.db` on a network share.
