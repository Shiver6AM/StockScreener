# Deploying StockScreener on Oracle Cloud (Always Free)

This guide takes you from no account to the dashboard on your phone. Allow about 1–2 hours. You'll need a computer with a terminal for the SSH steps (macOS Terminal, Windows Terminal/PowerShell or Linux).

> Decisions this follows: **Toronto** home region, **Pay-As-You-Go account** protected by a **quota policy** and a **$1 budget alert** (so only Always Free resources can be created), private access only through **Tailscale**. See `docs/ARCHITECTURE.md` §3.

---

## 1. Create the Oracle Cloud account

1. Go to **oracle.com/cloud/free** and choose **Start for free**.
2. Choose **Canada Southeast (Toronto)** as the **home region**. *This can't be changed later.*
3. Oracle asks for a credit card for identity verification.

### 1a. Protect against charges, then upgrade to Pay-As-You-Go

Upgraded accounts get Arm capacity far more easily and aren't subject to idle reclamation. Usage within the Always Free limits stays free. Set up these two protections **before** upgrading:

**Budget alert:** **☰ → Billing & Cost Management → Budgets → Create budget**. Name it `zero-spend`, target the root compartment, monthly amount **$1**. Add an alert rule: *Actual spend*, *Absolute*, threshold **0.01**, with your email address.

**Quota policy** (blocks anything beyond the free Arm server and free storage): **☰ → Governance & Administration → Quota policies → Create quota policy**, named `always-free-only`, in the root compartment, with these statements:

```
zero compute-core quotas in tenancy
set compute-core quota standard-a1-core-regional-count to 4 in tenancy
set compute-core quota standard-a1-core-count to 4 in tenancy
zero compute-memory quotas in tenancy
set compute-memory quota standard-a1-memory-regional-count to 24 in tenancy
set compute-memory quota standard-a1-memory-count to 24 in tenancy
set block-storage quota total-storage-gb to 200 in tenancy
```

(Arm servers are limited both per availability domain and region-wide. Both pairs of lines are needed, or server creation fails with `QuotaExceeded`.)

**Upgrade:** **☰ → Billing & Cost Management → Upgrade and Manage Payment → Pay As You Go**. Confirmation can take from minutes to a day.

## 2. Create an SSH key (on your computer)

Windows (PowerShell):

```powershell
mkdir "$env:USERPROFILE\.ssh" -Force
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\oracle_stockscreener" -C "stockscreener"
Get-Content "$env:USERPROFILE\.ssh\oracle_stockscreener.pub"   # paste this line into Oracle
```

macOS / Linux:

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/oracle_stockscreener -C "stockscreener"
cat ~/.ssh/oracle_stockscreener.pub     # paste this line into Oracle
```

## 3. Create the server (VM)

In the Oracle console: **☰ → Compute → Instances → Create instance**.

| Setting | Value |
|---|---|
| Name | `stockscreener` |
| Image | **Canonical Ubuntu 24.04** (the aarch64 / ARM build; it's chosen automatically for Ampere) |
| Shape | **Change shape → Ampere → VM.Standard.A1.Flex**, **4 OCPUs, 24 GB memory** (or 1 OCPU / 6 GB to start if capacity is short; resize later) |
| Networking | **Create new virtual cloud network** + **Create new public subnet**. If "Assign public IPv4 address" is greyed out or off, add one after creation (step 3a). |
| SSH keys | **Paste public key** → contents of `oracle_stockscreener.pub` |
| Boot volume | **Specify a custom size: 150 GB** (Always Free includes ~200 GB in total) |

Check that the shape and the boot volume show the **Always Free-eligible** label, then click **Create**.

Leave the default firewall (security list) as it is: **only port 22 (SSH) open**. Don't open ports 8000 or 8501. The app is reached through Tailscale instead.

**"Out of host capacity" error?** Oracle has no free Arm capacity in the region right now (Toronto has a single availability domain). Retry automatically:
1. At the bottom of the create screen click **Save as stack** (this closes the wizard; the settings are kept in **Resource Manager → Stacks**).
2. Open **Cloud Shell** (the `>_` icon, top right), and upload or paste `infra/oracle/retry-create.sh` from this repo.
3. Find the stack OCID: `oci resource-manager stack list --compartment-id "$OCI_TENANCY" --query 'data[].{name:"display-name",id:id}' --output table`
4. Run `bash retry-create.sh <stack-ocid>`. It retries every 5 minutes and stops with **SUCCESS** when the server is created. Keep the Cloud Shell tab open; if it disconnects, run it again.

Once created, **never Stop the server** (a stopped Arm server gives up its capacity); use **Reboot** if needed. Resizing also needs free capacity.

### 3a. Add a public IP (if the server has none)

Instance page → **Attached VNICs** (or **Networking**) → click the VNIC → **IP administration** / **IPv4 addresses** → on the private IP row **⋮ → Edit** → **Public IP type: Ephemeral public IP** → **Update**.

## 4. First login and server setup

Copy the instance's **public IP** from its details page, then:

```bash
# Windows (PowerShell)
ssh -i "$env:USERPROFILE\.ssh\oracle_stockscreener" ubuntu@<PUBLIC_IP>
# macOS / Linux
ssh -i ~/.ssh/oracle_stockscreener ubuntu@<PUBLIC_IP>
```

The first time, type `yes` to trust the server.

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
| `SEC_USER_AGENT` | `StockScreener` followed by a space and your email, e.g. `StockScreener you@example.com`. The SEC requires a contact; without it, fundamentals for US-listed companies and insider trades are disabled |
| `TIINGO_API_KEY` | Optional. A free key from tiingo.com fills in prices for companies that left the S&P 500 and that Yahoo no longer has (see "Past S&P 500 members") |
| `TIINGO_DAILY` | `false` by default. `true` also makes Tiingo the main daily US price source (needs a paid Tiingo plan for the whole S&P 500) |
| `DISCORD_ADMIN_WEBHOOK_URL` | Optional: a Discord channel webhook for system warnings (**Channel settings → Integrations → Webhooks → New webhook → Copy URL**) |

(For 2 OCPU / 12 GB use `3GB` / `7GB` / `4g`; for 1 OCPU / 6 GB use `1GB` / `3GB` / `2g`, as in `.env.example`.)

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

The **System status** page should show Database, Redis and Background worker as **OK**.

**First data load:** on its first start the worker automatically loads the S&P 500 and S&P/TSX 60 lists, USD/CAD rates and 20 years of daily prices (`PRICE_HISTORY_YEARS`) for about 560 stocks, then computes signals. This takes roughly 15–30 minutes; progress shows under **Market data** and **Background jobs** on the status page. News starts loading too (every 30 minutes from then on; the FinBERT sentiment model, ~450 MB, downloads on first use). Fundamentals follow: SEC financials, insider trades (past year) and earnings releases, then earnings dates/estimates from Yahoo. Allow 1–3 hours for this one-time load; it runs in the background and the app is usable meanwhile. After that, prices update every weekday at 18:15 Toronto time, SEC filings every evening at 19:30, earnings dates every Saturday morning, and analyst estimates/short interest are snapshotted every weekday at 22:20 (Yahoo keeps no history of these, so the app builds its own). If you raise `PRICE_HISTORY_YEARS` later, the next evening's price job re-downloads each stock's history once. To run it by hand: `docker compose -f infra/docker-compose.yml --env-file .env exec worker stockscreener data bootstrap`. The utilization verdict appears after about a day of samples.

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

### Adding or changing the SEC contact later

```bash
cd ~/stockscreener && nano .env      # set: SEC_USER_AGENT=StockScreener you@example.com
grep ^SEC_USER_AGENT .env            # should print the line once
bash infra/oracle/deploy.sh
```

## 10. Automatic updates (recommended)

Once this is on, the server checks GitHub every 5 minutes. When `main` has a new commit whose
GitHub checks have passed, it runs `deploy.sh` for you and posts the result to your Discord
webhook (`DISCORD_ADMIN_WEBHOOK_URL` in `.env`, if set). Run once:

```bash
cd ~/stockscreener && bash infra/oracle/install-auto-update.sh
```

- Only `main` is deployed, and only after its checks pass. A commit whose checks or deploy
  failed is skipped (you get one Discord message) until a newer commit arrives.
- It never overlaps with a manual `deploy.sh`.
- See what it did: `journalctl -u stockscreener-update -n 50`. Check right now:
  `sudo systemctl start stockscreener-update`. Last deploy output:
  `~/.local/state/stockscreener/last-deploy.log`.
- Turn off: `bash infra/oracle/install-auto-update.sh --remove`.

After you change `.env`, still run `bash infra/oracle/deploy.sh` yourself (nothing new on GitHub
means nothing to trigger an update).

## 11. Day-to-day

| Task | Command (from `~/stockscreener`) |
|---|---|
| Update to the latest version now | `bash infra/oracle/deploy.sh` (automatic if section 10 is on) |
| See status | `docker compose -f infra/docker-compose.yml --env-file .env ps` |
| Follow logs | `docker compose -f infra/docker-compose.yml --env-file .env logs -f worker` |
| List users | `docker compose -f infra/docker-compose.yml --env-file .env exec api stockscreener list-users` |
| Restart everything | `docker compose -f infra/docker-compose.yml --env-file .env restart` |
| Export a research run | `docker compose -f infra/docker-compose.yml --env-file .env exec worker stockscreener research export 7 --out /data/research/out_7` |
| Export an optimizer run | `docker compose -f infra/docker-compose.yml --env-file .env exec worker stockscreener optimize export 3 --out /data/research/opt_3` |

### Turning sign-in off (and back on)

While only you can reach the app (over Tailscale), you can skip the login screen. Add
`AUTH_DISABLED=true` to `.env` and redeploy:

```bash
cd ~/stockscreener && echo "AUTH_DISABLED=true" >> .env && bash infra/oracle/deploy.sh
```

The app then acts as your admin account. Before sharing the app, change it to
`AUTH_DISABLED=false` in `.env` (`nano .env`) and run `bash infra/oracle/deploy.sh` again.

### Research runs: getting the files

The Research page downloads `report.md`, `summary.json` and `suggested_model.json` directly.
The dataset itself (`run_<id>.parquet`, often a few hundred MB) stays in the `research` volume.
To copy it off the server (e.g. to analyse it again on another computer):

```bash
docker compose -f infra/docker-compose.yml --env-file .env cp worker:/data/research/run_7.parquet .
docker compose -f infra/docker-compose.yml --env-file .env cp worker:/data/research/run_7.json .
# on your computer (PowerShell), then delete the copies on the server (rm run_7.*):
#   scp -i "$env:USERPROFILE\.ssh\oracle_stockscreener" "ubuntu@<PUBLIC_IP>:~/stockscreener/run_7.*" .
```

A run can also be started and exported from the command line:

```bash
docker compose -f infra/docker-compose.yml --env-file .env exec worker \
  stockscreener research run --user-id 1 --profile-id 1 --universe sp500
docker compose -f infra/docker-compose.yml --env-file .env exec worker \
  stockscreener research export 7 --out /data/research/out_7
```

### Optimizer runs

Start one from the **Optimizer** page and close the browser; it runs in the worker. A quick run
takes roughly one to three hours on the S&P 500, a full run several hours. It uses
`BACKTEST_WORKERS` processes (each holds the price and score history, a few hundred MB). The
page downloads `report.md`, `summary.json`, `suggested_model.json` and `strategy.json`. From
the command line:

```bash
docker compose -f infra/docker-compose.yml --env-file .env exec worker \
  stockscreener optimize run --user-id 1 --profile-id 1 --size quick
```

Tick **Deep search of the weights** (or add `--deep`) to also search thousands of weightings
inside technical and fundamental. It adds roughly 10-30 minutes to a quick run and 30-90
minutes to a full one, and about 1-2 GB of memory in the worker while it searches.
Also tick **Also try indicator settings** (or add `--deep-indicators`) to search the
indicators' lengths and thresholds too (RSI length, MACD, moving average, ...): roughly 10-30
minutes more, and somewhat more memory.

A model saved with non-default indicator settings scores a little slower (its technical
signals are recomputed from prices; the nightly job stores the defaults).

### Past S&P 500 members (survivorship fix)

Backtests, research and the optimizer use the S&P 500's real members on every date since 1996,
including companies that later left, once their history has loaded. It loads every Sunday by
itself; to load it right away (takes a few minutes):

```bash
docker compose -f infra/docker-compose.yml --env-file .env exec worker stockscreener data history
```

Yahoo still has prices for many former members, but not for most companies that were delisted
(bankruptcies, takeovers). For those, get a free key at tiingo.com, put it in `.env` as
`TIINGO_API_KEY=...` and restart. The free tier allows about 500 symbols a month, so the
nightly job fetches up to 40 a night (400 a month) and finishes within a month or two. Reports
show each year's **coverage** (share of that year's members with prices); trust years with 95%
or more.

Research and optimizer runs on the S&P 500 include these extra stocks, so they take longer
than before.

### Analysing a dataset on a Windows PC (optional)

Only the analysis runs locally; the dataset is built on the server. About 3 GB of RAM for the
full S&P 500. Keep the files on the SSD if you can (the HDD works, just slower to load).

1. Install uv (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. Get the code: `git clone https://github.com/Shiver6AM/StockScreener` (or download the ZIP
   from GitHub), then `cd StockScreener\backend` and `uv sync --no-dev`.
3. Put `run_7.parquet` and `run_7.json` in one folder, then:
   `uv run stockscreener research analyze C:\research\run_7.parquet --out C:\research\out_7`
4. Open `out_7\report.md`; upload it with `summary.json` to Claude for a second opinion.

## Troubleshooting

- **Can't open the dashboard:** check that Tailscale is connected on your device, and that `BIND_ADDRESS` in `.env` matches `tailscale ip -4` on the server. Re-run `deploy.sh` after changing `.env`.
- **"Background worker: NOT RUNNING":** run `... logs worker` and look for errors.
- **Oracle emails about idle reclamation:** these don't apply to Pay-As-You-Go accounts. On a free account, check the System status page; memory use should sit well above 20% with the Postgres settings above.
- **Instance was stopped:** start it again from the console (**Instance → Start**). If the data is lost, create a new VM, follow this guide, and restore the latest off-server backup.
