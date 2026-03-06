# URL Guardian

A Discord bot that monitors website uptime through Google Sheets and alerts your team only when something actually changes — no noise, no repeated pings.

## How it works

- Reads a list of URLs from a Google Sheet tab called `Monitoring` (Column A = label, Column B = URL)
- Checks every URL every 2.5 minutes using async HTTP HEAD requests
- **Active** = HTTP 200–399 | **Inactive** = anything else (timeout, 4xx/5xx, redirect loop, connection failure)
- Sends a Discord alert **only when status changes** — not on every check
- `!status` command prints the full live status table in chat
- On crash or credential failure, attempts to DM the bot owner directly

---

## Project structure

```
url-guardian/
├── bot.py                       Main bot — all logic lives here
├── requirements.txt             Python dependencies (pinned major versions)
├── .env.example                 Copy this to .env and fill your values
├── .gitignore
├── deploy/
│   └── url-guardian.service     systemd unit for Linux production deploy
└── scripts/
    └── bootstrap_ubuntu.sh      One-time server setup script (Ubuntu 24.04)
```

---

## Prerequisites

- Python 3.11 or higher
- A Discord server where you have admin rights to add bots
- A Google account to create the spreadsheet and service account
- A DigitalOcean or similar Ubuntu VPS (for 24/7 hosting)

---

## Step 1 — Google Cloud & Sheets setup

**1.1 Create a Google Cloud project**

1. Go to [console.cloud.google.com](https://console.cloud.google.com/)
2. Click the project dropdown at the top → **New Project**
3. Name it anything (e.g. `url-guardian`) and click **Create**

**1.2 Enable the Google Sheets API**

1. In the left sidebar: **APIs & Services** → **Library**
2. Search `Google Sheets API` and click **Enable**

**1.3 Create a service account**

1. In the left sidebar: **IAM & Admin** → **Service Accounts**
2. Click **Create Service Account**
3. Name it `url-guardian-sa`, click **Create and Continue**, then **Done**
4. Click the service account → **Keys** tab → **Add Key** → **Create new key** → choose **JSON** → **Create**
5. A JSON file downloads to your machine — keep it somewhere safe

**1.4 Set up the Google Sheet**

1. Create a new Google Sheet at [sheets.google.com](https://sheets.google.com)
2. Rename the default tab to exactly `Monitoring`
3. Fill in your URLs:
   - Column A: a short label (`Homepage`, `API`, `Dashboard`)
   - Column B: full URL including protocol (`https://example.com`)
4. Click **Share**, paste the `client_email` value from your JSON key file, and set access to **Viewer**
5. Copy the Sheet ID from the URL — it's the string between `/d/` and `/edit`:
   `https://docs.google.com/spreadsheets/d/<SHEET_ID>/edit`

**1.5 Convert the JSON key to a single line**

Your `.env` file needs the entire JSON on one line. Run this and copy the output:

```bash
python3 -c "import json; print(json.dumps(json.load(open('path/to/service-account.json'))))"
```

---

## Step 2 — Discord bot setup

**2.1 Create the application**

1. Go to [discord.com/developers/applications](https://discord.com/developers/applications)
2. Click **New Application**, name it `URL Guardian`
3. Open the **Bot** tab → click **Add Bot** → confirm

**2.2 Configure bot permissions**

Under the **Bot** tab:

- Scroll to **Privileged Gateway Intents** and enable **Message Content Intent**
- Click **Reset Token**, then copy the token — you only see it once

**2.3 Invite the bot to your server**

1. Open **OAuth2** → **URL Generator**
2. Scopes: check `bot`
3. Bot Permissions: check `View Channels`, `Send Messages`, `Read Message History`
4. Copy the generated URL at the bottom, open it in a browser, and authorize the bot to your server

**2.4 Get the target channel ID**

1. In Discord: **Settings** → **Advanced** → enable **Developer Mode**
2. Right-click the channel where you want alerts posted → **Copy Channel ID**

---

## Step 3 — Local setup and first run

```bash
git clone <your-repo-url> url-guardian
cd url-guardian

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
```

Open `.env` and fill in all four required values:

```env
DISCORD_TOKEN=your_bot_token_here
DISCORD_CHANNEL_ID=1234567890123456789
GOOGLE_SHEET_ID=your_sheet_id_here
GOOGLE_SERVICE_ACCOUNT_JSON={"type":"service_account","project_id":"..."}
```

Run the bot:

```bash
python bot.py
```

If everything is configured correctly, the bot logs in, prints `logged in as URL Guardian#XXXX`, and runs the first monitoring cycle immediately. Type `!status` in your Discord channel to see the current status table.

---

## Step 4 — Production deployment on Ubuntu

### 4.1 Create a droplet

1. DigitalOcean → **Create** → **Droplets**
2. Image: **Ubuntu 24.04 LTS**
3. Plan: Basic — 1 GB RAM / 1 vCPU ($6/month) is more than enough
4. Add your SSH public key under **Authentication**
5. Create the droplet and note the IP address

### 4.2 Bootstrap the server

From your local machine — replace `YOUR_IP` and `YOUR_REPO_URL`:

```bash
ssh root@YOUR_IP "apt update && apt install -y git && \
  git clone YOUR_REPO_URL /opt/url-guardian && \
  bash /opt/url-guardian/scripts/bootstrap_ubuntu.sh"
```

This installs Python 3, configures the UFW firewall (SSH only inbound, all outbound allowed), and prepares the environment.

### 4.3 Deploy the app

SSH into the server and run:

```bash
cd /opt/url-guardian
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
nano .env       # fill in your real values
```

### 4.4 Install and start the systemd service

```bash
cp /opt/url-guardian/deploy/url-guardian.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now url-guardian
systemctl status url-guardian --no-pager
```

The bot now starts automatically on every server reboot.

---

## Day-to-day operations

**Follow live logs:**
```bash
journalctl -u url-guardian -f
```

**Restart after a config change:**
```bash
systemctl restart url-guardian
```

**Pull updates and redeploy:**
```bash
cd /opt/url-guardian
git pull
source .venv/bin/activate
pip install -r requirements.txt
systemctl restart url-guardian
```

**Check status from Discord:**
```
!status
```

---

## Environment variables reference

| Variable | Required | Description |
|---|---|---|
| `DISCORD_TOKEN` | Yes | Bot token from the Discord Developer Portal |
| `DISCORD_CHANNEL_ID` | Yes | ID of the channel where alerts are posted |
| `GOOGLE_SHEET_ID` | Yes | Sheet ID from the Google Sheets URL |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Yes | Full service account JSON as a single-line string |
| `STATE_FILE` | No | Path for the state file (default: `state.json`) |

---

## Validating everything works

1. Bot shows as **Online** in your Discord server member list
2. Type `!status` in the target channel — you get a formatted status table back
3. In your Google Sheet, change one URL to something invalid like `https://thisdomaindoesnotexist.invalid`
4. Wait up to 2.5 minutes — you get a 🔴 `INACTIVE` alert in Discord
5. Revert the URL — you get a 🟢 `ACTIVE` recovery alert

---

## Notes

- `.env` and `state.json` are excluded from Git via `.gitignore` — never commit them
- The bot uses HEAD requests to keep load minimal on monitored hosts
- State is persisted to disk after every cycle so reboots don't reset tracking
- If credentials expire or break mid-run, the error is logged and a DM is sent to the Discord application owner
