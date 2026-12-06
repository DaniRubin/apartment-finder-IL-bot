# apartment-finder-il-bot

An apartment-rental watcher for Israel. It checks the big Israeli listing
sites a few times a day, keeps only the apartments that match what you want
(rooms, price, area on the map), and **emails you a tidy digest of the new
ones** — never the same apartment twice.

It reads from three sources:

- **Yad2** (יד2)
- **Madlan** (מדלן)
- **Facebook** — Marketplace + rental groups

It runs **on your own Mac**, 3 times a day, completely free.

---

## ⭐ The easy way: let Claude Code set it up for you

If you have **[Claude Code](https://claude.com/claude-code)** installed, you
don't need to understand any of the commands below. Just open this project
folder in Claude Code and paste this one message:

> **Set up apartment-finder-il-bot on my Mac so it scans Yad2, Madlan and
> Facebook 3 times a day and emails me the new apartments. Run `./install.sh`,
> then run the setup wizard with me (it asks for my sending Gmail + app
> password, who should receive the alerts, my rooms/price, and which
> neighborhoods I want), log me into Facebook, and confirm the schedule is
> running.**

Claude Code will run `./install.sh`, then the **setup wizard** interviews you
for everything — the sender Gmail, the recipients, your filters, and your
areas — writes your personal `.env` + `config.yaml`, and primes the database
so your first email isn't a flood. Everything below is that same process done
by hand.

### First run asks you everything (per person)

The **very first time** the bot runs it launches an interactive **setup
wizard** that asks you, in plain language:

1. **The Gmail it sends alerts FROM** + its App Password.
2. **Who receives the alerts** (one or more addresses).
3. **Rooms & price range.**
4. **Which neighborhoods** you want — just type their names in Hebrew. The
   wizard looks each one up on OpenStreetMap and builds your map search area +
   street lists automatically.

It then writes *your* `.env` and `config.yaml` and primes the database. So the
setup is **personal to each person** — everyone who clones this gets their own
areas and their own alerts. To change anything later, re-run the wizard:

```bash
.venv/bin/python -m tools.setup_wizard
```

> **Who sends the email?** Alerts are sent **from the Gmail account you enter
> in the wizard** (`GMAIL_USER`), using that account's App Password. The
> recipients can be any addresses — they don't have to be that Gmail.

---

## What you need first (5 minutes, one time)

1. **A Mac** that's on and logged in during the day (a laptop is fine — see
   [Keep the Mac awake](#keep-the-mac-awake)).
2. **A Gmail account** to send the email alerts from. You'll create a free
   **App Password** (a special 16-character password just for apps):
   - Turn on **2-Step Verification**:
     <https://myaccount.google.com/signinoptions/two-step-verification>
   - Then create an App Password:
     <https://myaccount.google.com/apppasswords>
   - Copy the 16 characters it gives you (it looks like `abcd efgh ijkl mnop` —
     you can drop the spaces). This is **not** your normal Gmail password.
   > The alert emails can be sent to any address(es) you like — it doesn't
   > have to be the same Gmail you send from.

That's it. No servers, no accounts, no monthly cost.

---

## Setup by hand

Open the **Terminal** app and run these, one block at a time.

### 1. Install

```bash
cd ~/Desktop/Dani/Projects/apartment-finder   # ...or wherever you put this folder
./install.sh
```

This sets everything up and installs the schedule that scans **3×/day at
08:00, 14:00, and 20:00**.

### 2. Run it once — the wizard asks you everything

```bash
.venv/bin/python -m src.main
```

The first time, this launches the **setup wizard**. Answer its questions
(sender Gmail + App Password, who gets the alerts, rooms/price, and your
neighborhoods by name). It writes your `.env` + `config.yaml`, then
automatically primes the database so your first scheduled email contains only
*genuinely new* listings — not a flood of everything already on the market.

> 🔒 Your `.env` (with the password) stays on your computer only — it's
> gitignored and never uploaded.

To change your settings later, re-run the wizard any time:

```bash
.venv/bin/python -m tools.setup_wizard
```

### 3. Turn on Facebook (optional but recommended)

Facebook needs you to log in once, in a real browser window:

```bash
.venv/bin/python tools/fb_login_auto.py
```

A Chrome window opens — just log into Facebook normally (including any 2FA).
It detects when you're in and saves the session, so you usually won't have to
do this again for a long time. Your login stays **only on your Mac**.

Facebook **groups** are on by default; **Marketplace** is off by default. Flip
them under `sources:` in `config.yaml`.

### 4. That's it

The wizard already primed the database and the schedule is installed, so
you'll start getting emails with **new** matches 3× a day automatically. To
run a scan right now by hand: `./scan.sh`.

---

## Day-to-day

- **You don't have to do anything** — alerts arrive by email on their own.
- **See the log** (what it did and when):
  `~/Library/Logs/apartmentfinder.log`
- **Run a scan right now, by hand:** `./scan.sh`
- **Stop the scanner:**
  `launchctl unload ~/Library/LaunchAgents/com.apartmentfinder.plist`
- **Start it again:**
  `launchctl load ~/Library/LaunchAgents/com.apartmentfinder.plist`
- **Change the scan times:** edit the `StartCalendarInterval` entries in
  `com.apartmentfinder.plist`, then re-run `./install.sh`.

### Keep the Mac awake

The scanner only runs while your Mac is **awake and logged in** (Madlan and
Facebook need a real logged-in browser). If a scan time is missed because the
Mac was asleep, it runs at the next wake. To make a laptop wake itself ~2
minutes before each scan:

```bash
sudo pmset repeat wake MTWRFSU 07:58:00
```

---

## Changing the area

The shipped area covers four neighborhoods. To search somewhere else:

- **Yad2 / Madlan** use the `polygon` (a shape on the map, as `[lat, lng]`
  corners). Draw your own by right-clicking points on Google Maps, or
  regenerate a polygon + the Facebook street lists automatically:
  ```bash
  .venv/bin/python tools/regen_streets.py
  ```
- **Madlan** also uses `madlan_url` — open your city's rentals page on
  madlan.co.il and paste its URL there.
- **Facebook** has no map coordinates, so it matches on **neighborhood names
  and street names** (`facebook_areas`). Add the names/spellings people
  actually type. Set `facebook_street_filter: false` to get everything.

> Tip: not technical? Ask Claude Code — *"change the search area to
> [neighborhood/city]"* — and it will update `config.yaml` for you.

---

## Is this safe / allowed?

- **Yad2 & Madlan:** the bot reads the same public search results you'd see in
  a browser. It runs from your home internet and your own screen.
- **Facebook:** scanning Marketplace/groups uses **your** logged-in account and
  is against Facebook's Terms of Service. The risk is small but real (an
  account could get flagged). Facebook is a *supplement* — if you're not
  comfortable, set `facebook_marketplace: false` and `facebook_groups: false`
  in `config.yaml` and just use Yad2 + Madlan.
- Your Gmail password lives only in your local `.env` and is never shared.

---

## Why it runs on your Mac (not the cloud)

By design. Madlan and Facebook block datacenter/cloud servers and headless
bots. Your Mac has a normal home internet address and a real screen, so all
three sources work — and it costs you nothing. The "already seen" database
(`seen.sqlite`) guarantees you're only ever emailed an apartment **once**, no
matter how often it scans.

---

## Troubleshooting

**No email ever arrives** — check `~/Library/Logs/apartmentfinder.log`. Common
causes: wrong `GMAIL_APP_PASSWORD` (must be the 16-char app password, not your
normal password), or nothing new matched yet.

**Yad2 returns 0 listings** — the site's data shape may have changed. See
`src/sources/yad2.py`.

**Madlan returns 0 listings** — the bot wall didn't clear. Delete the
`madlan_profile/` folder and run `.venv/bin/python -m src.main` once while
watching the screen so Chrome can pass a one-time challenge.

**Facebook says "session expired"** — log in again:
`.venv/bin/python tools/fb_login_auto.py`.

**Chromium download failed during install** — you're probably on a
corporate/VPN network that intercepts HTTPS (e.g. Zscaler, Netskope). Run
`./install.sh` from a normal home network. Yad2 + email still work without it.

**Start over / reset what's been seen** — delete `seen.sqlite` (you'll then be
re-notified about everything currently listed, so `--prime` again after).

---

## Publishing this to GitHub

This project is safe to push to a **public** repo as-is:

- `.env` (your password) and the browser login folders (`madlan_profile/`,
  `fb_profile/`) are in `.gitignore` and will **not** be uploaded.
- `config.yaml` ships with a placeholder `email_to` — put your real
  recipients there *after* cloning (it's fine to keep them private or share
  them; there are no secrets in `config.yaml`).

To create the repo:

```bash
cd ~/Desktop/Dani/Projects/apartment-finder
git init
git add .
git commit -m "Initial commit: apartment-finder-il-bot"
# then create an empty repo on GitHub and:
git remote add origin https://github.com/<you>/apartment-finder-il-bot.git
git push -u origin main
```

> Before pushing, double-check nothing secret is staged:
> `git status` should **not** list `.env`.
