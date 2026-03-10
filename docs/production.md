# Production Deployment

OpenUCC’s first production deployment is a single-VM setup built for low cost:

- one Hetzner VM
- Docker Compose
- Caddy for TLS
- PostgreSQL on the VM root disk
- GitHub Actions pushing images to GHCR
- host-level `systemd` timers for scrapes and backups

## Host bootstrap

## Provision Hetzner

Provision the VM and firewall from your workstation with Hetzner Cloud API access.
Install the local `hcloud` CLI first and use a project-scoped token via `HCLOUD_TOKEN`.

Prepare a provisioning env file:

```bash
cp deploy/env.hetzner.example deploy/.env.hetzner
```

Populate at least:

- `HCLOUD_TOKEN`
- `HCLOUD_SERVER_NAME`
- `HCLOUD_SSH_KEY_NAME`
- `HCLOUD_SSH_PUBLIC_KEY_FILE`
- `OPENUCC_DOMAIN`

Optional but recommended:

- `HCLOUD_SSH_ALLOWED_IPV4_CIDRS`
- `CLOUDFLARE_API_TOKEN`
- `CLOUDFLARE_ZONE_ID` or `CLOUDFLARE_ZONE_NAME`
- `CLOUDFLARE_CREATE_DNS=true`

If you want the DNS helper to run, the Cloudflare token needs zone read plus DNS edit access for the target zone.

Then create the server:

```bash
./scripts/provision_hetzner.sh
```

What it does:

- creates or reuses the SSH key in Hetzner
- creates or reuses a firewall that allows `80` and `443` globally and `22` only from your configured admin CIDRs
- creates or reuses the configured server type in `ash` (`cpx21` by default because `cx43` is not available in Ashburn)
- injects [cloud-init.prod.yaml](/Users/travcole/projects/openucc/deploy/cloud-init.prod.yaml) so Docker, UFW, and log rotation are ready on first boot
- optionally creates or updates the `A` record in Cloudflare when `CLOUDFLARE_CREATE_DNS=true`

If you prefer to manage DNS separately, you can run:

```bash
SERVER_IPV4=<server-ip> ./scripts/configure_cloudflare_dns.sh
```

After the first SSH login, wait for cloud-init to finish before cloning the repo or deploying:

```bash
cloud-init status --wait
```

## Host bootstrap fallback

If you already have an Ubuntu 24.04 host and are not using the Hetzner provisioning script, use the manual bootstrap path:

```bash
git clone <repo-url> /opt/openucc
cd /opt/openucc
sudo ./scripts/bootstrap_host.sh
cp deploy/env.prod.example deploy/.env.prod
```

Populate `deploy/.env.prod` with:

- `APP_IMAGE`
- `OPENUCC_DOMAIN`
- `POSTGRES_*`
- `OPENUCC_DATABASE_URL`
- `OPENUCC_DATABASE_URL_SYNC`
- B2 credentials and `BACKUP_PASSPHRASE`
- optional heartbeat URLs

The provisioning script does not fill `deploy/.env.prod`; it only creates the VM, firewall, and optional DNS record.

## Deploy

The production compose stack is in [compose.prod.yml](/Users/travcole/projects/openucc/deploy/compose.prod.yml).

Deploy manually:

```bash
cd /opt/openucc
./scripts/deploy.sh
```

The GitHub Actions workflow in [.github/workflows/deploy.yml](/Users/travcole/projects/openucc/.github/workflows/deploy.yml) does the same thing remotely after building and pushing the GHCR image.

For GitHub Actions deploys, set these repository or environment secrets:

- `PROD_SSH_HOST`
- `PROD_SSH_PORT`
- `PROD_SSH_USER`
- `PROD_SSH_PRIVATE_KEY`
- `GHCR_READ_TOKEN`

## API keys

Create the first private key:

```bash
docker compose --env-file deploy/.env.prod -f deploy/compose.prod.yml run --rm app openucc keys create internal
```

List and revoke keys:

```bash
docker compose --env-file deploy/.env.prod -f deploy/compose.prod.yml run --rm app openucc keys list
docker compose --env-file deploy/.env.prod -f deploy/compose.prod.yml run --rm app openucc keys revoke <prefix>
```

All `/api/v1/*` routes except `/api/v1/health` require `X-API-Key`.

## Backfills and refreshes

Run the initial cohort backfill in the planned order:

```bash
./scripts/backfill_initial_cohort.sh
```

Host-side script logs under `/var/log/openucc` should be rotated with the bundled
[openucc](/Users/travcole/projects/openucc/deploy/logrotate/openucc) logrotate policy:

```bash
sudo cp deploy/logrotate/openucc /etc/logrotate.d/openucc
sudo logrotate -f /etc/logrotate.d/openucc
```

Scheduled refreshes are driven by:

- [openucc-scrape@.service](/Users/travcole/projects/openucc/deploy/systemd/openucc-scrape@.service)
- the timer units in [/Users/travcole/projects/openucc/deploy/systemd](/Users/travcole/projects/openucc/deploy/systemd)

Install them on the host:

```bash
sudo cp deploy/systemd/*.service deploy/systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now \
  openucc-scrape-ct.timer \
  openucc-scrape-or.timer \
  openucc-scrape-ne.timer \
  openucc-scrape-co.timer \
  openucc-scrape-wi.timer \
  openucc-scrape-nm.timer \
  openucc-backup.timer \
  openucc-restore-drill.timer
```

## Backups and restore drills

Nightly backups:

```bash
./scripts/backup_db.sh
```

Monthly restore drill:

```bash
./scripts/restore_drill.sh
```

The restore drill downloads the latest nightly backup, restores it into a temporary PostgreSQL container, and verifies that `CT`, `CO`, and `OR` all have nonzero filing counts.

## Monitoring

Use:

- an external HTTP monitor against `/api/v1/health`
- heartbeat URLs for each scrape timer, backup, and restore drill
- `openucc monitor` for freshness/failure checks

Example:

```bash
docker compose --env-file deploy/.env.prod -f deploy/compose.prod.yml run --rm app openucc monitor
```
