# Weazel News Reporter Submission Bot

## How it works
1. A reporter presses **Submit a Report** and fills in name, in-game name, CID, title and description.
2. They press **Upload Evidence** and add up to 5 images, 3 videos, 5 other files and/or links.
   This is a second step because a Discord modal holds at most 5 components.
3. The report (`WN-0001`, …) is saved, then posted privately to management with review buttons.
4. Approve or Reject (with optional reason) notifies the reporter by DM. If DMs are closed, the bot
   pings them in the reporter channel without stating the decision; `/report_status` shows it.
   Approved and Rejected are final.

Managers can run `/report_history` to see who did what.

## Project structure
    weazel-news-bot/
    ├── bot.py               entry point
    ├── init_db.py           optional database initialisation
    ├── requirements.txt
    ├── .env.example
    ├── .gitignore
    ├── deploy/weazel-bot.service
    ├── tests/test_bot.py
    └── weazel/
        ├── client.py        bot, startup, retries, channel lock
        ├── config.py        .env loading and logging
        ├── database.py      Supabase PostgreSQL schema and queries
        ├── delivery.py      posting to management, notifications
        ├── embeds.py
        ├── evidence.py      upload validation and storage
        ├── commands.py      slash commands
        └── views/
            ├── panel.py     submit button and forms
            └── review.py    management buttons

## 1. Create the bot and invite it
1. Open https://discord.com/developers/applications → **New Application**.
2. **Bot** tab: **Reset Token** and copy it. Keep it secret. No privileged intents are needed.
3. Replace `YOUR_APP_ID` (General Information → Application ID) and open:

       https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot+applications.commands&permissions=268553232

   This grants View Channel, Send Messages, Embed Links, Attach Files, Read Message History,
   Manage Channels and Manage Roles. The last two are only for locking the management channel.
4. **Reporter channel:** reporters need View Channel; the bot needs View, Send, Embed Links and
   Read History. You can turn off Send Messages for reporters.
5. **Management channel:** if it is already private, add the bot to it first.
6. In Server Settings → Roles, put the bot's role above the management roles.
7. Enable Developer Mode (User Settings → Advanced), right-click each management role → **Copy Role ID**.

### Management channel privacy
With `LOCK_MANAGEMENT_CHANNEL=true`, if @everyone can see the channel the bot denies it and allows
your management roles. It does not remove other roles' existing access; it logs a warning for each.
Server administrators can always see every channel. If @everyone can still view the channel,
reports are **held, not posted**, and retried every 2 minutes.

To manage privacy yourself: make the channel private, add the management roles and the bot, set
`LOCK_MANAGEMENT_CHANNEL=false`, and invite with `permissions=117760`.

## 2. Windows installation
1. Install Python 3.12 from https://python.org and tick **Add python.exe to PATH**.
2. Unzip the project, open the `weazel-news-bot` folder, type `cmd` in the address bar, press Enter.
3. Run:

       python -m venv .venv
       .venv\Scripts\activate.bat
       pip install -r requirements.txt
       copy .env.example .env
       notepad .env

4. Fill in `DISCORD_TOKEN` and `MANAGEMENT_ROLE_IDS`. In Supabase Dashboard, open **Connect**,
   copy the **Session pooler** URI, and paste it after `DATABASE_URL=`. Keep
   `sslmode=require` in that URI, then save.
5. Run:

       python init_db.py
       python bot.py

Stop with Ctrl+C. Logs are in `logs\bot.log`.

## 3. Local testing
Automated (no token needed):

    python -m unittest discover -s tests -v

One test prints a traceback on purpose (a simulated upload failure). The run should end with `OK`.

Live checklist, ideally in a test server with its own channel IDs in `.env`:
- The panel appears once. Restart the bot: the same panel still works. Delete it: it is reposted.
- Submit with a small image and video; check the management post and files.
- Submit the same title and description again: refused as duplicate.
- Upload a wrong type (a `.txt` under Images), or nothing at all: clear error, draft kept.
- Press a review button without a management role: refused.
- Restart, then press a button on an old report: it still works.
- Approve one and reject one with a reason; check the DMs. Repeat once with DMs closed.
- With a second account, confirm the management channel is invisible.

## 4. VPS deployment (Ubuntu/Debian, 24/7)
On the VPS:

    sudo apt update && sudo apt install -y python3 python3-venv unzip
    sudo useradd --system --home /opt/weazel-news-bot --shell /usr/sbin/nologin weazel

From your PC: `scp weazel-news-bot.zip user@SERVER_IP:/tmp/`

On the VPS:

    sudo unzip /tmp/weazel-news-bot.zip -d /opt
    cd /opt/weazel-news-bot
    sudo python3 -m venv .venv
    sudo .venv/bin/pip install -r requirements.txt
    sudo cp .env.example .env
    sudo nano .env
    sudo chown -R weazel:weazel /opt/weazel-news-bot
    sudo chmod 600 .env
    sudo cp deploy/weazel-bot.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now weazel-bot
    sudo systemctl status weazel-bot
    journalctl -u weazel-bot -f

Python 3.10 or newer is recommended. After changing code or `.env`: `sudo systemctl restart weazel-bot`.
Run only one copy of the bot per token.

### Backups and upkeep
Reports and drafts are stored in Supabase and are included in its database backups. Evidence files
remain local in `data/evidence`; with the service stopped, back them up with:

    sudo tar czf ~/weazel-backup.tar.gz -C /opt/weazel-news-bot data

Evidence files are kept indefinitely, so watch disk space. Discord's upload limit depends on the
server's boost level; larger videos should be submitted as links.

## Security notes
- Secrets live only in `.env`, which is git-ignored. If a token leaks, reset it.
- Uploaded files and links are untrusted. Common executable types are blocked, but nothing is
  virus-scanned, so reviewers should open files and links with care.
- Mentions in user text are disabled, so reports cannot ping @everyone.
