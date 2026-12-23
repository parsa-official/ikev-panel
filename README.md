# IKEv2 panel for brooog

A web panel for managing customers on a server set up with `brooog-ikev2` (strongSwan). English by default, with a complete Persian translation (right-to-left, EN / فا switch). Mobile first: it behaves like an app on a phone and like a dashboard on a computer.

The admin area is a single-page app (Vue 3 + Ant Design Vue) that talks to a JSON API under `/api/` (Django REST framework, the same session login and CSRF protection as before, no tokens in the browser). It is **built on the developer's computer and committed**, so the server never needs Node.js: install and update are unchanged. The previous Django-template pages stay at `/legacy/` until the new app is confirmed complete.

- **One customer = one user with up to two logins of the same name:** username + password (iPhone, iPad, Mac, Windows, and Android if you like) and a certificate file `NAME.p12` (Android). Traffic, expiry and the device limit are shared by both.
- Live server status (CPU, RAM, disk, network, strongSwan), live connections with a disconnect button, usage charts, top users.
- Create users from a phone in a bottom sheet with ready-made day and traffic buttons, then a delivery card with step-by-step setup for each device's **built-in VPN client**, a **one-tap iPhone profile**, a **one-file strongSwan profile** for Android, and a short "copy message" for Telegram.
- A status link for every customer (`/s/<token>/`), expiry that starts at the first connection, periodic traffic reset, bulk create (up to 200), device limit, importing logins that already exist on the server.
- Sequential usernames (`user01`, `user02`, ...), short numeric passwords, and a per-address rate limit on new IKE connections to make those safe.
- Light and dark themes (following the system until you choose), installable on the phone's home screen (PWA, caches static files only), nothing loaded from a CDN (fonts, icons and every library are inside the project).
- The admin login locks an address out for 15 minutes after 5 wrong passwords (`PANEL_LOGIN_FAIL_LIMIT`, `PANEL_LOGIN_FAIL_WINDOW`, `PANEL_LOGIN_LOCK_SECONDS` in `/etc/ikevpanel.env`).

## How it works

| Part | Runs as | Does |
|---|---|---|
| `ikevpanel-web` | the limited user `ikevpanel` | Only the web pages. It writes changes to the database and never runs a command on the server or reads root's files. |
| `ikevpanel-worker` | root | Every 30 seconds reads the server and its connections, applies usage, expiry, traffic limits, device limits and resets, runs `brooog-ikev2` (`--add-user`, `--del-user`, `--add-cert`, `--del-cert`, `--psk new`), keeps the firewall rate limit in line with the settings, and copies what the web app needs (certificate files, CA, the PSK) into the data folder (group `ikevpanel`, mode 640). |

So a break-in to the web page cannot run commands on your server. Even changing the panel's own port is a request row in the database that the worker carries out. An expired customer is not deleted: their logins are taken off the server and their connections cut, so they can be renewed later.

## Install and update

**One command** (Ubuntu 22.04+ or Debian 12+, as root):

```
bash <(curl -Ls https://raw.githubusercontent.com/parsa-official/ikev-panel/main/install.sh)
```

It checks the system, installs brooog-ikev2 when it is missing (`--devices all --auth eap,psk,cert --yes`), and turns on certificate (Android file) logins on an existing brooog **without restarting strongSwan** (`deploy/brooog-cert.py`: a `brooog-cert` connection in `/etc/swanctl/conf.d/brooog-cert.conf` built from brooog's own settings, `AUTH` gets `cert`, `swanctl --load-conns`). It asks two things only: the domain or IP (default: this server's IP) and the panel port (default: a random free one, never 80/443/3000 or a port in use); `--yes` takes the defaults, `--address` / `--port` set them. HTTPS uses `/etc/letsencrypt/live/<domain>` when it exists (synced every day), otherwise a self-signed certificate. It installs the latest GitHub release (the main branch when there is none), opens the port, creates the admin `admin` with a random password and prints the URL, username and password. Running it again **updates** and keeps every setting, user and file; a panel that was made public by hand (port 8090, cert sync, systemd drop-in) is moved over without losing anything (see below).

Then type **`ikevpanel`** for the menu: status, restart, login info, reset admin password, change port, update, backup, restore, logs, uninstall (the VPN itself is never touched). Each item also works as `ikevpanel status`, `ikevpanel port 24813`, `ikevpanel backup`…

From a clone instead (the same installer underneath, the panel then listens on this server only until you open it):

```
git clone https://github.com/parsa-official/ikev-panel.git
cd ikev-panel
sudo bash deploy/install.sh
```

The server gets only what it runs (about 4 MB: the Django app with the built admin app, translations, `deploy/`); never `frontend/` sources, tests, docs, APKs or zips.

**Update** (your settings, users and database are kept):

```
cd ikev-panel
git pull
sudo bash deploy/install.sh
```

At the end of a fresh install it asks for the panel's admin username and password (for scripts, set `IKEVPANEL_ADMIN_USER` and `IKEVPANEL_ADMIN_PASSWORD` first). Then `vpn_check` runs: `all good` means the panel can reach strongSwan.

### Opening the panel

By default the panel listens on this server only (`127.0.0.1`). Open it through an SSH tunnel:

```
ssh -L 8000:127.0.0.1:8000 root@YOUR_SERVER        # use the port the installer printed
```

and browse to `http://127.0.0.1:8000`.

### Public access with HTTPS (optional)

In `/etc/ikevpanel.env`:

```
PANEL_BIND=0.0.0.0:8090
PANEL_HTTPS=1
PANEL_TLS_CERT=/var/lib/ikevpanel/panel.crt
PANEL_TLS_KEY=/var/lib/ikevpanel/panel.key
PANEL_TLS_SOURCE_DIR=/etc/letsencrypt/live/example.com      # optional: synced from here
DJANGO_ALLOWED_HOSTS=example.com,127.0.0.1,localhost
DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com:8090
```

then `sudo bash deploy/install.sh` (or `systemctl restart ikevpanel-web`).

- With both `PANEL_TLS_CERT` and `PANEL_TLS_KEY` the web server speaks HTTPS (`deploy/run-web.sh`); with neither it speaks plain HTTP.
- **`PANEL_TLS_SOURCE_DIR`** is a Let's Encrypt `live` folder. `ikevpanel-cert` (daily via `ikevpanel-cert.timer`, or `sudo ikevpanel-cert`) copies `fullchain.pem` and `privkey.pem` into the two files above and restarts the panel only when the certificate really changed. It refuses a certificate and key that do not belong together. It only reads certbot's files; for instant updates after a renewal add your own certbot deploy hook that calls `/usr/local/sbin/ikevpanel-cert`.
- **Firewall:** `ikevpanel-fw` opens the TCP port of `PANEL_BIND` (when it is public) every time `ikevpanel-web` starts, and closes old ones. It touches only `INPUT` rules tagged `ikevpanel-web`. **Ports 80, 443 and 3000 belong to other projects on this server**: both the firewall helper and the Settings page refuse them, and Docker, nginx and certbot's configuration are never touched.
- You can change the port and address later on the **Settings** page.

### If you made it public by hand before

If the panel was made public with a `ikevpanel-web.service.d/public.conf` drop-in (`--certfile`, `--keyfile` and an iptables line) and your own `ikevpanel-cert` script, the same `git pull` and `sudo bash deploy/install.sh` migrate it:

1. The old setup is detected and **backed up** to `/root/ikevpanel-backup-<date>/` (env file, drop-in, certificate script and timer).
2. Its values move into `/etc/ikevpanel.env`: `PANEL_TLS_CERT`, `PANEL_TLS_KEY`, `PANEL_TLS_SOURCE_DIR` (read from the old script). `PANEL_BIND`, the allowed hosts, the CSRF origins and `PANEL_HTTPS` stay exactly as they are.
3. **The new launcher is tried first**, on a spare local port with the same certificate; only if the login page answers over HTTPS is the drop-in removed.
4. After the switch the panel is restarted and checked again; if it does not answer, **the drop-in is put back** and you are told.
5. The duplicate untagged firewall rule is removed after success; the managed one stays. certbot's own deploy hook is untouched and still works.

If the new launcher cannot start, nothing is removed and the old way keeps running; the installer prints why.

## Customers: two logins, shared limits

| Login | For | On the server |
|---|---|---|
| Username + password | iPhone, iPad, Mac, Windows (and Android) | `--add-user NAME PASSWORD` |
| Android file | Android | `--add-cert NAME` (a file `NAME.p12`) |

Choose «Both» (default, configurable), «iPhone & Windows» or «Android» when creating, and change it later on the edit page.

- **Traffic, expiry and the device limit are shared.** Usage from both logins adds to one number. The device limit counts every live connection of the customer, whatever login it used; extra devices (newest first) are disconnected, nothing is revoked.
- Connections are matched to a customer by how they signed in (connection name `brooog-eap` / `brooog-cert`), never by the name a device claims. A PSK device calling itself "ali" is not customer ali. A certificate identity of `CN=NAME` or `NAME` both work.
- **When a customer is not active** (expired, out of traffic, disabled, deleted) both logins are removed (`--del-user`, and `--del-cert` which revokes the certificate) and all their connections are cut.
- **When they become active again** (renewal, more traffic, enabling, monthly reset) the password login returns with the **same password**. A revoked certificate never comes back, so a **new** certificate and `.p12` file (new file password) is issued and the card says «the Android file changed, send it again» until you open the delivery card. Extending someone who is still active never touches the certificate.
- If certificate logins are off on the server (`AUTH` in `/etc/brooog-ikev2.conf` has no `cert`), the Android options are disabled and the panel shows the command to turn them on. It is re-checked every worker cycle:

```
brooog-ikev2 --auth eap,psk,cert        # list every method you want to keep on
```

  This **re-runs brooog's install**: strongSwan restarts and connections drop for a moment, the PSK file is deleted if you leave `psk` out, and a certificate called `vpnuser` is made if there is none. The CA certificate does not change, so devices that trust it keep working.

## New usernames and passwords

- **Usernames:** Settings → New users has a **prefix** (default `user`) and the **number of digits** (default 2). The create form is pre-filled with the next free name: the highest existing number for that prefix plus one (`user01`, `user02`, ... after `user99` it grows to `user100`; gaps are not refilled). It counts panel users **and** logins that exist on the server but not in the panel, so it never suggests a taken name. The field stays editable and the **Next** button refills it. Bulk create uses the same prefix and continues from the next number. If a name is taken meanwhile (two browser tabs) saving shows an error with the next free name.
- **Start on first connection** is on by default and pre-checked on the create and bulk forms (it applies when you set a number of days; without days there is no expiry). Un-check it for one user to count the days from creation.
- **Passwords:** by default generated passwords are **digits only, 6 long**, from a cryptographically secure generator (`secrets`). Settings: «Numeric passwords only» and «Generated password length» (6 to 12; **8+ digits recommended**). Typed passwords need at least 6 characters, digits only while the numeric setting is on, otherwise English letters and digits. Existing users keep their passwords. The `.p12` file password is made by brooog and cannot be changed; it is shown as it is.

### Brute-force protection

Short numeric passwords and sequential usernames are easy to guess, so each source address is limited on **new** IKE connections with an iptables rule in the **raw** table (so brooog's own rules and their order cannot affect it):

```
iptables -t raw -I PREROUTING -p udp --dport 500 -m hashlimit --hashlimit-mode srcip --hashlimit-name ikevpanel-ike \
  --hashlimit-above 12/minute --hashlimit-burst 24 -m comment --comment ikevpanel -j DROP
```

Defaults are 12 per minute with a burst of 24, which is generous for many customers behind one mobile-carrier address. It is on by default, switchable and adjustable on the Settings page, and the page shows whether it is active. The worker keeps it in line with the settings every cycle; `ikevpanel-fw.service` puts it back at boot. Only rules tagged `ikevpanel` in raw/`PREROUTING` are ever touched. To check by hand: `sudo ikevpanel-manage --as-root ike_limit status` (or `print`, `apply`, `remove`). Uninstalling (below) removes it.

## The delivery card and the customer link

After creating a user (and from the **Share** button of any user: users table, user page, actions menu) the «Share with the customer» window opens with a tab for every device the customer has a login for. It shows the details with copy buttons and **step-by-step setup for the device's built-in VPN client**, no extra app needed. On phones a «Share…» button opens the phone's own share sheet (Telegram, WhatsApp…) with the message in the chosen language and the setup QR code as a PNG; on desktop it is hidden and the copy buttons are used:

- **iPhone / iPad / Mac:** install `ca.mobileconfig` (only when the server has its own CA), turn on full trust if asked (Settings → General → About → Certificate Trust Settings), then Settings → General → VPN & Device Management → VPN → Add VPN Configuration: Type IKEv2, Server = Remote ID = the server address, Local ID empty, User Authentication = Username.
- **Android 11+ with username and password:** install `ca.pem` as a CA certificate, then add a VPN of type IKEv2/IPSec MSCHAPv2 (server address and server identifier = the server address).
- **Android 11+ with the file:** install `NAME.p12` as a VPN & app user certificate (it asks for the file password), then add a VPN of type IKEv2/IPSec RSA and pick that certificate (its CA comes with it).
- **Android 10 and older** have no built-in IKEv2: use the strongSwan app from Google Play with the same details.
- **Windows:** install `ca.cer` into Local Computer → Trusted Root Certification Authorities (only when needed), then run `windows-setup.ps1` as administrator, or add an IKEv2 VPN in Settings → Network & internet → VPN.

Menu names differ a little between phone brands; the card says so once.

**The message.** It is built once in the backend as a structure (title, fields, links: `vpn/message.py`) and rendered three ways. The card shows exactly what each button copies (a Telegram / Plain / Hidden links toggle):

- **«Copy for Telegram»** (main button): only the three values are wrapped in backticks, so after sending, Telegram shows each as a separate tap-to-copy monospace value:

  ```
  🔐 Account – user07

  Server: `vpn.example.com`
  Username: `user07`
  Password: `482913`

  📲 Setup: https://panel.example.com:8090/i/Xk3p9QaZ2m?lang=en
  ```
- **«Copy (plain)»**: the same text without backticks, for other apps.
- **«Copy with hidden links»** (experimental): puts HTML and plain text on the clipboard together. The values are `<code>` and the links are words with a hidden URL («📲 Setup»). Some Telegram apps keep this formatting on paste and some don't.

**Message language** is separate from the panel's: the card has its own EN / فا switch above the preview, and all three buttons copy the chosen language. It starts at Settings → Message → «Default message language» (Persian by default; English, Persian or «Same as the panel»). Your last choice is remembered per admin in the browser. The links carry the language (`/i/<token>?lang=fa`, `/g?lang=fa`, `/s/<token>/?lang=fa`), so the pages open in the message's language (they still have their own switch). In Persian the labels are Persian, but the values stay Western digits and left to right. No invisible direction marks are added: Telegram would copy them along with a tapped value.

The `📲 Setup` line is always there. Extra lines can be added in Settings → Message, all **off** by default since v2.2 (the setup page has everything; an update switches the two that used to be on, Android certificate and Setup guide, off): Android certificate, Setup guide (`/g`), iPhone one-tap profile and status page. The Android line only appears with CERT=own-ca; a user with an Android file gets `🤖 Android file: …/s/<token>/user07.p12 – file password: …` instead.

For a Telegram bot: `GET /api/users/<id>/message/?lang=en|fa&format=telegram|plain|html` returns `{text, structure}`. Without `format` it returns all three renderings plus the structure (admin session required).

**Short links.** Files that belong to no account have short public paths with no token. They hold no secret, are rate limited and `noindex`:

| Link | What it is |
|---|---|
| `/ca` | the server CA `ca.pem` (`application/x-x509-ca-cert`, download), only with CERT=own-ca |
| `/ca.mobileconfig`, `/ca.cer` | the CA for Apple devices / Windows |
| `/g` | the setup page without account data (below) |
| `/apk/strongswan.apk` | the strongSwan APK uploaded in Settings or imported with `import_assets` (404 until then) |

New status links have a 10-character token (base62 from `secrets`, about 59 bits, together with the per-address rate limit). Links made before v2.1 (43 characters) keep working. «Shorten link» (user menu, user page, and a bulk action for selected users) issues a short token. **The old link stops working**, so send the customer the new one.

**Per-user files** stay under the token (same checks and rate limit as the status page; a new link invalidates them):

| Link | What it is |
|---|---|
| `/i/<token>` | the setup page of this account (the `📲 Setup` link) |
| `/s/<token>/` | the status page |
| `/s/<token>/NAME.p12` | the current Android certificate file |
| `/s/<token>/NAME.mobileconfig` | iPhone / iPad / Mac profile made on the fly: the CA (own-ca only) + an IKEv2 VPN (AES-256-GCM, SHA2-256, DH group 19, 1440 min, MOBIKE on, redirect off), with the password inside unless Settings → Message says otherwise. Installing it again replaces it (stable identifiers). Open it in **Safari**, then Settings → Profile Downloaded → Install, and turn the VPN on. |
| `/s/<token>/NAME.sswan` | strongSwan app profile for Android: `ikev2-eap` with the CA, or `ikev2-cert` with a **passwordless** copy of the certificate inside and the CA as the remote certificate. It never holds a password |

**Setup page `/i/<token>`.** One link per customer (the status token, short or long) that opens the right setup for the visitor's device: public, rate limited, `noindex`, mobile first, the same look as the status page, with its own EN / فا switch (it opens in the message language; `?lang=` wins). The device comes from the User-Agent: an iPhone or iPad shows the iPhone methods; iPadOS that says "Macintosh" is recognised in the browser (`navigator.maxTouchPoints`); Android shows the Android methods; anything else shows tabs iPhone / Android / Computer (Windows text). A «Not your device?» link always opens the tabs, and `?d=ios|android|windows` picks one. On a phone the page has the account status line (traffic left, days left), the **recommended** method as a full card with «⭐ Recommended», and the other method folded under it as «Other way». Nothing else.

| Platform | Method | Steps |
|---|---|---|
| iPhone | **IKEv2 app** (default) | App Store button → «Add VPN Connection» (no certificate step: not needed) → Server / «Password (EAP)» / Username / Password, each with a copy button → connect. Note: ignore the app's "Need a server" banner. |
| iPhone | **Profile (one file)** | open in Safari (copy-link button) → «Install profile» (`/s/<token>/NAME.mobileconfig`) → Settings → Profile Downloaded → Install → Settings → VPN, turn on «brand». |
| Android | **strongSwan app** (default) | Google Play or «⬇ Direct download (APK)» (when uploaded; version, size and the «install from this source» hint) → «Import account» (`/s/<token>/NAME.sswan`). A certificate login gets a passwordless copy of its certificate inside the profile, so nothing is typed (only a "second window to install a certificate: OK" step). A password login gets "type the password while importing". → connect. |
| Android | **IKEv2 app** | Google Play button only (the IKEv2 app is not hosted as an APK) → server certificate file (`/ca`, own CA only: the app's «Server CA Certificate» field) → Server / «Password (EAP)» / Username / Password → connect. |

Methods a login can't use are left out (a certificate-only customer gets only strongSwan; the iPhone tab then says the account is for Android). Customers never see the app maker's name: the client app is always «IKEv2 app» (internal keys keep `brooog`).

Settings → **«Setup page»**: the recommended method per platform, and the **brand name** (default "VPN") the VPN gets on the phone, as "{brand}" or "{brand} – {username}" (iPhone profile, strongSwan profile). Settings → **«Android app file»**: the **strongSwan** APK (package `org.strongswan.android`); the IKEv2 app is Google Play only. The file is checked: a real APK with a binary `AndroidManifest.xml` (package and version are read from it), the right package, not a split APK (`.apks` / `.xapk` / a lone `base.apk` are refused: they don't install on other phones), at most 120 MB. Package, version and SHA-256 are stored; the files live in `PANEL_DATA_DIR/apk/` (never in git) and are served at `/apk/strongswan.apk` as `application/vnd.android.package-archive`, rate limited. Step 1 of the strongSwan method shows the Google Play badge and, when the APK is there, a «⬇ Direct download (APK)» badge (side by side, stacked on narrow phones) with version · size · «allow installing from this source» under it. Badges keep their natural width and the icon's height on the icon's row (the second one wraps under the first on a phone). When the panel hands out the strongSwan APK, the page footer has one line «strongSwan: open source (GPL) · source». iPhone methods only have the App Store badge; the iPhone IKEv2-app method has no certificate step (not needed), the profile carries the CA. Step pictures are previews (at most ~300 px wide, 420 px high; 360 px on a computer), tap for full screen. Each method card shows the app's icon (the profile method a neutral settings mark). The web server runs threaded gunicorn workers, so a slow 100 MB download does not tie up or time out a worker.

**Importing the strongSwan APK on the server** (the files are too big for some browser uploads through a proxy): copy your `guide-assets.zip` (or folder) to the server and run

```
sudo ikevpanel-manage --as-root import_assets /root/guide-assets.zip --dry-run   # check only
sudo ikevpanel-manage --as-root import_assets /root/guide-assets.zip
```

It finds every `.apk` in the zip, recognises the app by its package name, checks it exactly like an upload, stores it and prints the version and SHA-256. Split APKs, unknown apps and the IKEv2 app (Google Play only) are skipped with a clear message. `--as-root` is needed to read `/root`; the imported files are handed to the web user. `--images` also imports the screenshots as your own pictures (replacing yours on those steps); usually not needed, because the panel ships them as defaults.

**Default guide pictures.** The panel ships step pictures for the iPhone profile and strongSwan methods and one overview picture for the iPhone IKEv2 app (`vpn/static/vpn/guide/<method>/…webp`, WebP, at most 1080 px wide, no metadata); the Android IKEv2 app has none. A step shows your own pictures when it has any, otherwise the defaults. Settings → Setup guide marks steps that use defaults and offers «Replace» and «Reset to default». Every method also has an **overview picture** slot per language («Overview image (FA)» / «(EN)»): one picture of all steps, shown once at the top of the method card (up to 480 px wide; tap for full screen, pinch or tap to zoom) in that language only. The iPhone IKEv2-app method ships a Persian overview (a 2×2 grid read right to left) instead of pictures per step; on the English page it has no picture until you upload an EN one. They are rebuilt from a local `guide-assets` folder (git-ignored) with `venv/bin/python deploy/tools/build_guide_defaults.py guide-assets`.

Settings → **«Setup guide»**: pictures per method **and per step**, so each picture appears next to its step (a step without one shows only text); Windows has its pictures above the steps. Upload PNG/JPG/WebP (at most 3 MB each, checked to be real images), reorder within a step (drag or arrows), captions in English and Persian, delete. They are re-encoded without metadata, shrunk to at most 1280 px wide, saved as JPEG in `PANEL_DATA_DIR/guide/` and served with a one-year cache. Pictures of the v2.1 guide are listed as «Pictures of the previous guide» until you move each to a step or delete it.

**`/g`** is the same page without account data, to share publicly: no values (they show «from your message»), no per-user files (those steps say to use the 📲 Setup link), only the public CA files. The delivery card shows the setup link with its QR code and «Download QR (PNG)»; the status page has a «Set up this VPN on your device» button.

The customer page has a big «Install on iPhone» button (with a note to use Safari and a copy-link button) and a «strongSwan app (one file)» button under the Android guide; the admin card has «Download iPhone profile».

The customer's own page (`/s/<token>/`) needs no login, has no link to the admin area, is `noindex` and rate limited, and has its own EN / فا switch (default English, remembered in a cookie). Files are served by the same token and always the **current** `.p12`. "Make a new link" invalidates the old one. The user page has the link, a copy button and a QR code. **Anyone with the link can connect**, so send it only to the customer. If you open the panel through a tunnel, set the base address of customer links in Settings → Display.

## More features

- **Start on first connection**, **periodic traffic reset** (daily, weekly, monthly; a customer who ran out of traffic is active again, with a new certificate if they have one) and a **device limit**.
- **Passwordless Android file (strongSwan).** For every certificate login the root worker decrypts brooog's `NAME.p12` with `/etc/brooog-ikev2/clients/NAME.pass` and exports the client certificate + key only, with an **empty** password and Android-compatible algorithms (PBE-SHA1-3DES, SHA-1 MAC), to `PANEL_DATA_DIR/certs/NAME/NAME-nopw.p12` (group ikevpanel, 640). It works in a private temp folder (700) and deletes the plain key at once. It is made again whenever the certificate is reissued, and once for every existing certificate after the update (40 per worker cycle). It uses `-legacy` on OpenSSL 3 and works without it on 1.1. This copy is only ever put inside the `.sswan`; the `.p12` download for the built-in Android VPN is the original file with its password.
- **«Add Android file login»** (user menu, a bulk action for selected users, and a hint in the delivery card for password-only users): the worker adds a certificate (`--add-cert`) next to the password login, which is left as it is. New users get «Both» by default when the server has the certificate login.
- **Bulk create** (Users → Bulk create): prefix, count (up to 200), start number, digits, login type and all limits. The result page has "copy all", a CSV (name, password, file password, link, status), a zip of the Android files and a printable page. Server-side work is spread over several worker cycles so usage counting is never delayed.
- **Logins on the server that are not in the panel** (such as `vpnuser` from the install) appear in a dashboard card; "Add to panel" imports them with no expiry or limit without changing anything on the server (a login of the other type is added to the existing customer of that name).
- **Live connections:** login, method, public and internal IP, connected since, traffic, current speed, and a Disconnect button that the worker carries out within one cycle. The PSK page lists live PSK devices.
- **Usage history:** per day (in the panel's time zone), per customer and for the whole VPN, kept 180 days: a 30-day chart on the dashboard and on every user page, and the top users of the month.
- **Privacy:** strongSwan deliberately logs no connections, so the panel stores no customer IP in the database or logs. The live list is one small file (`/run/ikevpanel/live.json`, in memory) rewritten every cycle, with no history.

## Settings

- **Panel access:** current address, port and protocol. Choose a new port and address; **it shows the address you must open before you apply, and asks to confirm**. The worker edits `/etc/ikevpanel.env` (port, allowed hosts, CSRF origins), updates the firewall and restarts `ikevpanel-web`. Reserved ports (80, 443, 3000, SSH and the VPN's) and ports another program is using are refused, in the form and again in the worker.
- **Users list:** the «Online» column shows a dot and `online/max` devices (`1/2`, `1/∞` without a limit): green = active and online, gray = active and offline, red = not active. Inactive users' names are red, active ones blue; the reason (Expired, Out of traffic, Disabled) is in the tooltip and aria-label. Sorting by Online puts the inactive users last.
- **Admin account**, **New users** (username pattern, passwords, defaults: 30 days and 1 device for a new install; an update changes them only if they were still empty), **Message** (extra link lines, default message language, password inside the iPhone profile), **Setup page** (recommended methods, brand name), **Android app files** (strongSwan and IKEv2-app APKs), **Setup guide** (pictures per step), **Brute-force protection**, **Display** (language, theme, time zone, Jalali dates in Persian, customer link base address).

## Three sign-in methods on the server

| Method | Per person? | Expiry and traffic limit |
|---|---|---|
| Username + password | yes | yes |
| Certificate (.p12) | yes | yes (`--del-cert` really revokes: CRL and `revocation = strict`) |
| Shared key (PSK) | **no** | **no** |

**PSK bypasses the panel:** anyone with the key connects with no expiry and no limit, and the panel cannot restrict them (they appear as "outside the panel"). A new key disconnects every PSK device. If you need limits per person, do not give out the PSK.

If the server has its own CA (`CERT=own-ca`) each device installs the server certificate once (`ca.mobileconfig`, `ca.pem`, `ca.cer`); with a domain and Let's Encrypt that is not needed.

## Test by hand after installing

1. Create a test customer with «Both», open the delivery card and try both logins from two phones. Usage must add up.
2. Disable that customer: both connections drop within half a minute and connecting again is **refused** (the most important certificate test). Enable again: the password is unchanged, the Android file is new and must be installed again.
3. Set «Max devices» to 1 and connect two devices: the second is disconnected.
4. In «Live connections» check the method, the internal address and the speed, and try Disconnect.
5. The dashboard card for server-only logins should show `vpnuser`; add it and check it still connects.
6. Open the customer link in a private window and download the files.
7. If you made the panel public: after `sudo ikevpanel-cert` (or a certificate renewal) the panel opens with the new certificate.
8. Check the rate limit rule: `sudo iptables -t raw -S PREROUTING | grep ikevpanel` shows one rule, and the Settings page says Active.

## Useful commands

```
systemctl status ikevpanel-worker ikevpanel-web ikevpanel-fw
journalctl -u ikevpanel-worker -f                       # live worker log (English)
sudo ikevpanel-manage --as-root vpn_check               # can it reach strongSwan; which methods are on; which files exist
sudo ikevpanel-manage --as-root ike_limit status|print|apply|remove
sudo ikevpanel-manage changepassword NAME               # or use Settings → Admin account
sudo ikevpanel-cert                                     # sync the web certificate from Let's Encrypt now
sudo ikevpanel-fw check                                 # what the firewall helper would do (changes nothing)
sudo nano /etc/ikevpanel.env                            # settings (then restart ikevpanel-web and ikevpanel-worker)
```

**Uninstall** (the VPN itself and the logins it made are not touched):

```
systemctl disable --now ikevpanel-web ikevpanel-worker ikevpanel-cert.timer ikevpanel-fw   # stopping ikevpanel-fw removes the rate-limit rule
sudo ikevpanel-fw remove                                 # also removes the web port rule
rm -rf /opt/ikevpanel /var/lib/ikevpanel /etc/ikevpanel.env /usr/local/bin/ikevpanel-manage /usr/local/sbin/ikevpanel-fw /usr/local/sbin/ikevpanel-cert /etc/systemd/system/ikevpanel-*.service /etc/systemd/system/ikevpanel-cert.timer
userdel ikevpanel
```

## License

MIT (see `LICENSE`). Third-party files keep their own licenses: htmx (`vpn/static/vpn/htmx-LICENSE.txt`), Inter and Vazirmatn (SIL OFL, next to the fonts). The brooog-ikev2 script is not shipped: the installer downloads it from brooog.com.

## Development

Try it without a server: `VPN_BACKEND=fake` keeps users, certificates, the PSK, server settings, firewall rules and sessions in a JSON file.

```
pip install -r requirements.txt            # add -r requirements-dev.txt for the tools below
export VPN_BACKEND=fake DJANGO_DEBUG=1
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver                 # one terminal
python manage.py run_worker                # another
```

Edit `data/fake_backend.json` to add sessions (`"kind"`: `eap`, `cert` or `psk`).

### The admin app (frontend/)

Vue 3, Ant Design Vue 4 (only the components used are bundled), Vite, vue-router, vue-i18n (`src/i18n/en.js`, `src/i18n/fa.js`), Pinia, dayjs + jalaliday, uPlot, vite-plugin-pwa, ESLint. JavaScript, no TypeScript. **Node.js 20.19+ is needed on your computer only.**

```
cd frontend
npm ci                      # exact versions from package-lock.json
npm run dev                 # http://127.0.0.1:5173, hot reload; /api, /static, /s/ go to Django on :8000 (run it as above)
npm run lint                # ESLint + every t('key') exists in en.js and fa.js
npm run build               # writes vpn/static/vpn/app/ (hashed files + manifest.json + sw.js)
npm run test:e2e            # Playwright smoke test with your installed Chrome against a throw-away Django (fake backend)
```

**After changing anything in `frontend/`, run `npm run build` and commit `vpn/static/vpn/app/` together with the source.** GitHub Actions (`.github/workflows/ci.yml`) runs `npm ci && npm run build` and fails if the committed build is stale; it also runs the Django checks and tests.

How it is served: `vpn/views_spa.py` renders one HTML shell for every admin route (`/`, `/users`, `/users/<id>`, `/bulk`, `/live`, `/psk`, `/settings`, `/login`) from Vite's `manifest.json`, sets the CSRF cookie and `window.__PANEL__ = {basePath, language, version}`. The service worker is served from the admin root and caches only `/static/vpn/app/` files, never pages or API answers. The JSON API is in `vpn/api/` and uses `vpn/services.py` (shared with the legacy pages) and the same forms for validation.

**Releasing:** change `frontend/` → `npm run lint && npm run build && npm run test:e2e` → bump `PANEL_VERSION` in `panel/settings.py` (and `version` in `frontend/package.json`) → commit source + build → push. On the server: `git pull && sudo bash deploy/install.sh` as always.

**Tests**

```
VPN_BACKEND=fake python manage.py test vpn          # logic, worker, API (auth, CSRF, lockout, validation, every endpoint), one-tap files, both languages
bash deploy/tests/test-install.sh                   # the installer on a sandbox server made public by hand, without Node.js (101 checks)
cd frontend && npm run test:e2e                     # the admin app in Chrome: create/deliver/act/bulk, the guide upload, the drawer and the three copy buttons at 320/375/390 px, EN/فا × light/dark at 320–1440 px
python deploy/tests/ui_check.py http://127.0.0.1:8000/legacy admin PASSWORD   # the legacy pages' layout
```

The installer test changes nothing outside a temporary folder: `systemctl` and `iptables` are fakes, but the real gunicorn starts, so "the panel answers over HTTPS" is really checked. The rate-limit test also runs the real `iptables` inside a throw-away user + network namespace when the machine allows it.

**Translations.** English is the source language; the Persian catalog is `locale/fa/LC_MESSAGES/django.po`, and the compiled `django.mo` is committed so servers need no gettext. After changing any text:

```
python deploy/tools/i18n_tool.py update     # add new strings to django.po
# translate the new entries in django.po
python deploy/tools/i18n_tool.py compile    # write django.mo
python deploy/tools/i18n_tool.py check      # fails on missing translations or mismatched %(placeholders)s
```

With gettext installed, `python manage.py makemessages -l fa` and `python manage.py compilemessages` do the same. A test fails if the catalog is incomplete or the `.mo` is stale. JavaScript strings come from a small JSON catalog rendered by `{% js_catalog %}`. Digits and dates follow the language: English uses Western digits and Gregorian dates; Persian uses Persian digits and Jalali dates (switchable); usernames, passwords, IPs and keys are always Western digits, left to right.

**Code map:** `frontend/` (the admin app), `vpn/api/` (its JSON API), `vpn/services.py` (actions shared by the API and the legacy pages), `vpn/views_spa.py` (the app's HTML shell), `vpn/profiles.py` (`.mobileconfig` / `.sswan`), `vpn/message.py` (the copy message), `vpn/views_guide.py` + `vpn/guideimg.py` (`/ca`, `/g` and its pictures), `vpn/lockout.py` (login lockout), `vpn/backend.py` (everything that talks to the VPN server), `vpn/worker.py` (the root worker), `vpn/ikelimit.py` (the rate-limit rule), `vpn/naming.py` and `vpn/passwords.py`, `vpn/delivery.py` (cards, guides, messages), `vpn/hostctl.py` (editing the env file), `vpn/sysstat.py` (server numbers from `/proc`), `vpn/views.py` (legacy pages, at `/legacy/`), `vpn/views_public.py`, `vpn/forms.py`, `vpn/templates/`, `vpn/static/`, `deploy/`; the brooog script every command was checked against is downloaded from brooog.com, not shipped here. The admin area can be moved under a secret path with `PANEL_ADMIN_PREFIX=manage-x7k2`; customer links stay at `/s/...`. Terminal output (worker log, `vpn_check`, installer, backend errors) is always English.

---

# فارسی (خلاصه)

پنل مدیریت مشتری‌های VPN روی سرور `brooog-ikev2`. زبان پیش‌فرض انگلیسی است و با دکمه‌ی «EN | فا» (بالای صفحه، منوی «More» موبایل و صفحه‌ی ورود) به فارسی راست‌به‌چپ عوض می‌شود. انتخاب برای هر ادمین ذخیره می‌شود و صفحه‌ی مشتری هم کلید و کوکی جدا دارد.

**نصب و آپدیت روی سرور (یک دستور):**

```
bash <(curl -Ls https://raw.githubusercontent.com/parsa-official/ikev-panel/main/install.sh)
```

فقط دامنه یا IP و پورت پنل رو می‌پرسه (پیش‌فرض: IP سرور و یه پورت آزاد تصادفی). اگه brooog نصب نباشه نصبش می‌کنه، و اگه ورود با گواهی خاموش باشه بدون ری‌استارت strongSwan روشنش می‌کنه. اجرای دوباره یعنی آپدیت. بعدش `ikevpanel` رو بزن تا منو بیاد. از روی کلون هم مثل قبل `git pull && sudo bash deploy/install.sh` کار می‌کنه.

اگه قبلاً پنل رو دستی عمومی کرده بودی (drop-in با `--certfile`)، همین دستور همه‌چیز رو به تنظیم‌های `PANEL_TLS_*` منتقل می‌کنه، اول مکانیزم جدید رو روی یه پورت محلی امتحان می‌کنه، از قبلی پشتیبان می‌ذاره (`/root/ikevpanel-backup-*`) و اگه چیزی جواب نداد برش می‌گردونه. به پورت‌های ۸۰، ۴۴۳ و ۳۰۰۰، Docker، nginx و تنظیمات certbot دست نمی‌زنه.

**چیزهای جدید (نسخه ۲.۱):**

- **پیام اکانت:** عنوان «🔐 اکانت – نام» و سه دکمه: «کپی برای تلگرام» (فقط سرور، نام کاربری و رمز داخل بک‌تیک‌اند تا در تلگرام با یک لمس کپی شوند)، «کپی ساده» و «کپی با لینک پنهان» (آزمایشی؛ بعضی نسخه‌های تلگرام قالب را نگه می‌دارند و بعضی نه). پیش‌نمایش دقیقاً همان چیزی است که کپی می‌شود.
- **زبان پیام جدا از زبان پنل:** کلید EN / فا بالای پیش‌نمایش. پیش‌فرض از تنظیمات ← پیام («فارسی» پیش‌فرض است) و آخرین انتخاب در مرورگر یادش می‌ماند. لینک‌ها `?lang=` دارند تا راهنما و صفحه‌ی وضعیت با همان زبان باز شوند.
- **لینک‌های کوتاه:** `/ca` (گواهی اندروید)، `/ca.mobileconfig`، `/ca.cer` و `/g` بدون توکن. توکن کاربرهای جدید ۱۰ کاراکتر است و لینک‌های قدیمی هم کار می‌کنند. «کوتاه کردن لینک» برای یک کاربر یا گروهی (لینک قبلی دیگر کار نمی‌کند).
- **راهنمای تصویری `/g`:** تب آیفون (با برنامه Brooog یا VPN داخلی)، اندروید و ویندوز، با اسلاید تصویر و توضیح. تصویرها را در تنظیمات ← «راهنمای نصب» بارگذاری، مرتب و حذف کنید. صفحه‌ی وضعیت مشتری دکمه‌ی «راهنمای نصب (تصویری)» دارد.
- **فرم کاربر جدید:** برچسب‌های کوتاه «یوزر و رمز / فایل اندروید / هر دو» که روی گوشی‌های کوچک بیرون نمی‌زنند. پیش‌فرض ۳۰ روز و ۱ دستگاه است (در آپدیت فقط اگر قبلاً خالی بوده عوض می‌شود).
- **API برای ربات تلگرام:** `GET /api/users/<id>/message/?lang=fa&format=telegram`

**چیزهای جدید (نسخه ۲):**

- **پنل مدیریت جدید** با Vue 3 و Ant Design Vue (مثل 3x-ui): داشبورد با وضعیت زنده‌ی سرور (هر ۳ ثانیه)، جدول کاربران بدون اسکرول افقی روی لپ‌تاپ و کارت روی موبایل، فیلتر، جستجو، مرتب‌سازی، صفحه‌بندی، انتخاب چندتایی (تمدید، افزایش حجم، فعال/غیرفعال، حذف)، کشوی «کاربر جدید» (روی موبایل از پایین باز می‌شه)، کارت تحویل، صفحه‌ی کاربر، ساخت گروهی، اتصال‌های زنده، PSK و تنظیمات. تم تیره/روشن (پیش‌فرض: تم سیستم) و EN/فا با تاریخ شمسی. صفحه‌های قبلی تا وقتی تأیید کنی در `/legacy/` می‌مونن.
- **پیام کوتاه:** «کپی پیام» فقط سرور، نام کاربری، رمز و یک خط اندروید (لینک `ca.pem`، یا برای کاربر فایل‌دار لینک `.p12` و رمز فایل) رو کپی می‌کنه؛ بدون Remote ID و بدون راهنما. خط آیفون و لینک وضعیت رو از تنظیمات ← پیام روشن کن.
- **نصب یک‌لمسی:** لینک `‎/s/<token>/NAME.mobileconfig` برای آیفون/آیپد/مک (باید با Safari باز بشه، بعد Settings ← Profile Downloaded ← Install) و `NAME.sswan` برای اپ strongSwan اندروید. گزینه‌ی «رمز داخل پروفایل آیفون» پیش‌فرض روشنه.
- **قفل ورود:** ۵ رمز اشتباه از یک آدرس، ورود به پنل رو برای اون آدرس ۱۵ دقیقه می‌بنده.

**توسعه‌ی پنل (فقط روی لپ‌تاپ، Node.js نسخه‌ی ۲۰ به بالا):**

```
cd frontend
npm ci
npm run dev        # توسعه با بارگذاری خودکار (جنگو روی پورت 8000)
npm run lint
npm run build      # خروجی در vpn/static/vpn/app/
npm run test:e2e   # تست با کروم
```

**بعد از هر تغییر در `frontend/` حتماً `npm run build` بزن و پوشه‌ی `vpn/static/vpn/app/` رو هم کامیت کن.** GitHub Actions اگه بیلد کامیت‌شده قدیمی باشه خطا می‌ده. روی سرور Node لازم نیست و آپدیت مثل قبل `git pull && sudo bash deploy/install.sh` هست.

**تست دستی بعد از آپدیت:** با `sudo iptables -t raw -S PREROUTING | grep ikevpanel` باید یه قانون ببینی؛ یه یوزر «هر دو» بساز و هر دو ورود رو امتحان کن؛ غیرفعالش کن و ببین وصل شدن دوباره رد می‌شه؛ لینک مشتری رو توی پنجره‌ی ناشناس باز کن؛ و اگه پنل رو عمومی کردی بعد از `sudo ikevpanel-cert` آدرس پنل با گواهی جدید باز بشه.
