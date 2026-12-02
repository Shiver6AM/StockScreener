# Deploying StockScreener on Oracle Cloud (Always Free)

This guide takes you from no account to the dashboard on your phone. Allow about 1–2 hours. You'll need a computer with a terminal for the SSH steps (macOS Terminal, Windows Terminal/PowerShell or Linux).

> Decisions this follows: **Toronto** home region, **free account type** (no Pay-As-You-Go upgrade), private access only through **Tailscale**. See `docs/ARCHITECTURE.md` §3.

---

## 1. Create the Oracle Cloud account

1. Go to **oracle.com/cloud/free** and choose **Start for free**.
2. Choose **Canada Southeast (Toronto)** as the **home region**. *This can't be changed later.*
3. Oracle asks for a credit card for identity verification. The free account type isn't charged as long as you only use resources marked **Always Free**.
4. Don't click **Upgrade to Pay As You Go**. (We decided to stay on the free account type.)

## 2. Create an SSH key (on your computer)

```bash
ssh-keygen -t ed25519 -f ~/.ssh/oracle_stockscreener -C "stockscreener"
cat ~/.ssh/oracle_stockscreener.pub     # you'll paste this into Oracle
```

## 3. Create the server (VM)

In the Oracle console: **☰ → Compute → Instances → Create instance**.

| Setting | Value |
|---|---|
| Name | `stockscreener` |
| Image | **Canonical Ubuntu 24.04** (the aarch64 / ARM build; it's chosen automatically for Ampere) |
| Shape | **Change shape → Ampere → VM.Standard.A1.Flex**, **4 OCPUs, 24 GB memory** |
| Networking | Create a new virtual cloud network (defaults are fine). **Assign a public IPv4 address: yes** (needed for SSH) |
| SSH keys | **Paste public key** → contents of `oracle_stockscreener.pub` |
| Boot volume | **Specify a custom size: 150 GB** (Always Free includes ~200 GB in total) |

Check that the shape and the boot volume show the **Always Free-eligible** label, then click **Create**.

**"Out of host capacity" error?** This is common for free accounts in busy regions. Options:
- Try again later. Early morning or late evening often works, and it can take a few days.
- Try a different **availability domain** if the region offers more than one.
- Start smaller (**2 OCPUs / 12 GB**) and resize later: **Instance → Edit → Shape**.

Leave the default firewall (security list) as it is: **only port 22 (SSH) open**. Don't open ports 8000 or 8501. The app is reached through Tailscale instead.

## 4. First login and server setup

Copy the instance's **public IP** from its details page, then:

```bash
ssh -i ~/.ssh/oracle_stockscreener ubuntu@<PUBLIC_IP>
```

You're now on the server. The setup script lives in the (private) repo, so get the code first (step 5) and then run it.

## 5. Get the code onto the server (read-only deploy key)

On the server:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N "" -C "stockscreener-server"
cat ~/.ssh/github_deploy.pub
```

On GitHub: **Repo → Settings → Deploy keys → Add deploy key**. Paste the key, leave **Allow write access unticked**, and save. Then on the server:

```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/github_deploy
EOF
git clone git@github.com:Shiver6AM/StockScreener.git ~/stockscreener
bash ~/stockscreener/infra/oracle/setup-server.sh
exit      # log out, then SSH back in so Docker permissions apply
```

## 6. Join your Tailscale network

1. Create a free account at **tailscale.com** (Google/Microsoft/GitHub login is fine).
2. On the server: `sudo tailscale up` and open the link it prints to approve the server.
3. Get the server's private Tailscale address: `tailscale ip -4` (looks like `100.x.y.z`).
4. Install the **Tailscale app** on your phone and laptop and sign in with the same account.

## 7. Configure and start StockScreener

```bash
cd ~/stockscreener
cp .env.example .env
nano .env
```

Set at least:

| Variable | Value |
|---|---|
| `POSTGRES_PASSWORD` | A long random string (e.g., output of `openssl rand -base64 32`) |
| `BIND_ADDRESS` | Your server's Tailscale IP from step 6 (`100.x.y.z`) |
| `PG_SHARED_BUFFERS` | `6GB` |
| `PG_EFFECTIVE_CACHE_SIZE` | `14GB` |
| `PG_SHM_SIZE` | `7g` |
| `DISCORD_ADMIN_WEBHOOK_URL` | Optional: a Discord channel webhook for system warnings (**Channel settings → Integrations → Webhooks → New webhook → Copy URL**) |

(If you started with 2 OCPU / 12 GB, use `3GB` / `7GB` / `4g` instead.)

Start everything (the first build takes several minutes):

```bash
bash infra/oracle/deploy.sh
```

Create your login:

```bash
docker compose -f infra/docker-compose.yml --env-file .env exec api stockscreener create-user --admin
```

## 8. Open the dashboard

With Tailscale on, open **`http://100.x.y.z:8501`** (your server's Tailscale IP) on your phone or laptop. On a phone, use **Add to Home Screen** for an app-like icon.

The **System status** page should show Database, Redis and Background worker as **OK**. The utilization verdict appears after about a day of samples.

**Adding your wife or brother-in-law later:** invite them to your tailnet from the Tailscale admin console (or share just this machine with them), then create an app login for each: `... exec api stockscreener create-user` (without `--admin`).

## 9. Backups

Local nightly backups (keeps the latest 14):

```bash
crontab -e
# add this line:
15 3 * * * /home/ubuntu/stockscreener/infra/oracle/backup.sh >> /home/ubuntu/backup.log 2>&1
```

**Off-server copies (recommended):** if the server is ever reclaimed, local backups go with it.
1. In the console: **Storage → Buckets → Create bucket** named `stockscreener-backups` (standard tier). Optionally add a lifecycle rule to delete objects older than 60 days.
2. On the server, install and configure the OCI CLI:
   `bash -c "$(curl -L https://raw.githubusercontent.com/oracle/oci-cli/master/scripts/install/install.sh)"` then `oci setup config`, and upload the API key it generates under **Profile → API keys**.
3. Add `OCI_BUCKET=stockscreener-backups` to `.env`.

### Restoring a backup

```bash
C="docker compose -f infra/docker-compose.yml --env-file .env"
$C stop api worker ui
$C exec -T db psql -U stockscreener -d postgres -c "DROP DATABASE stockscreener" -c "CREATE DATABASE stockscreener"
$C exec -T db psql -U stockscreener -d stockscreener -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()"
$C exec -T db pg_restore -U stockscreener -d stockscreener --no-owner < backups/<file>.dump
$C exec -T db psql -U stockscreener -d stockscreener -c "SELECT timescaledb_post_restore()"
$C start api worker ui
```

## 10. Day-to-day

| Task | Command (from `~/stockscreener`) |
|---|---|
| Update to the latest version | `bash infra/oracle/deploy.sh` |
| See status | `docker compose -f infra/docker-compose.yml --env-file .env ps` |
| Follow logs | `docker compose -f infra/docker-compose.yml --env-file .env logs -f worker` |
| List users | `docker compose -f infra/docker-compose.yml --env-file .env exec api stockscreener list-users` |
| Restart everything | `docker compose -f infra/docker-compose.yml --env-file .env restart` |

## Troubleshooting

- **Can't open the dashboard:** check that Tailscale is connected on your device, and that `BIND_ADDRESS` in `.env` matches `tailscale ip -4` on the server. Re-run `deploy.sh` after changing `.env`.
- **"Background worker: NOT RUNNING":** run `... logs worker` and look for errors.
- **Oracle emails about idle reclamation:** check the System status page. Memory use should sit well above 20% with the Postgres settings above.
- **Instance was stopped:** start it again from the console (**Instance → Start**). If the data is lost, create a new VM, follow this guide, and restore the latest off-server backup.
