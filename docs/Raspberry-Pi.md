# Breezarr on a Raspberry Pi (or another Linux device)

If HTFanControl runs on a Raspberry Pi, run Breezarr on the same Pi. It can then write straight into HTFanControl's
`windtracks` folder, and you use it from a browser on any computer or phone, much like HTFanControl's own page.
Radarr and Kodi stay where they are; Breezarr talks to them over the network.

Download **Breezarr-VERSION-RaspberryPi.tar.gz** from the [Releases page](https://github.com/RelinquishedAll/Breezarr/releases).
It holds the program, the installer and this guide, and nothing for Windows. (The one Windows file in it, `Open_Breezarr_SSH_tunnel.bat`,
is for your own Windows PC and is also offered as a download of its own.)

Contents: [HTFanControl may not start](#before-you-install-htfancontrol-may-not-start-on-a-current-raspberry-pi-os) ·
[Install](#install) · [Opening it](#opening-it) · [What is different](#what-is-different-from-running-on-your-own-computer) ·
[The login](#the-login) · [Without the installer](#without-the-installer) · [If something does not work](#if-something-does-not-work)

## Before you install: HTFanControl may not start on a current Raspberry Pi OS

Skip this if HTFanControl already runs on your Pi.

HTFanControl's Raspberry Pi release was built in 2023 on .NET 5, which only works with OpenSSL 1.1 or older. Current Raspberry Pi OS
(Debian 12 "Bookworm" and 13 "Trixie") ships OpenSSL 3, so on a fresh install HTFanControl can crash as soon as it starts. This is a
problem of HTFanControl on those systems, not of Breezarr (Breezarr only needs Python). I ran into it on Raspberry Pi OS "Trixie"
(64-bit) and the fix below worked there. Bookworm has the same OpenSSL 3, so it may need the same fix, but I have not tried that.

You do not need to reflash the card: install the old library **next to** the new one. Nothing is replaced. On the Pi:

    cd /tmp
    ARCH=$(dpkg --print-architecture)      # arm64 on 64-bit Raspberry Pi OS, armhf on 32-bit
    wget https://archive.debian.org/debian/pool/main/o/openssl/libssl1.1_1.1.1w-0+deb11u1_${ARCH}.deb
    sudo apt install ./libssl1.1_1.1.1w-0+deb11u1_${ARCH}.deb libicu76
    sudo systemctl restart HTFanControl
    sudo systemctl status HTFanControl

- `status` should now say **active (running)**. To see why it stopped before the fix, run `journalctl -u HTFanControl -e`.
- `libicu76` is the name on Trixie. On Bookworm it is `libicu72`, which is normally installed already, so leave it out there.
- If you named the HTFanControl service differently, use that name instead of `HTFanControl`.
- OpenSSL 1.1 no longer gets security updates. Only a program that asks for that exact library uses it (here, HTFanControl); the rest of
  the system keeps using OpenSSL 3. Keep HTFanControl on your home network, as you would anyway.
- I used a 64-bit system. The 32-bit file (`armhf`) exists in the same place but I have not tried it.

## Install

Get the files onto the Pi (for example `wget` the release's link, or copy the file over with `scp`), then:

    tar xzf Breezarr-VERSION-RaspberryPi.tar.gz
    cd Breezarr-VERSION
    sudo bash install/install.sh

(Using `git clone` of the repository works too; run the same installer from the cloned folder.)

It asks whether other devices on your network may open Breezarr (over plain HTTP, with a username and password you choose), then:

- copies Breezarr to `/opt/Breezarr` and keeps its settings in `/var/lib/breezarr`,
- finds HTFanControl in `/opt/HTFanControl` (use `--htfc DIR` if it is elsewhere),
- runs Breezarr as the owner of HTFanControl's folders. If those belong to root, it creates a user `breezarr` instead and gives it
  write access to just `Import` and `windtracks`, so the web page never runs as root,
- installs a `breezarr` command and a systemd service, and starts it.

To update, unpack the newer version and run the installer again. An update keeps your login, your saved settings, your port and
whether Breezarr is open to the network (add `--network`, `--local-only` or `--port N` to change them), and restarts the service.
`sudo bash install/install.sh --uninstall` removes the service and keeps your tracks and settings. `--help` lists the options for doing
all of this without questions.

## Opening it

Two ways, and you can have both:

- **On the network:** open `http://raspberrypi:8765` (use your Pi's name or IP address) in any browser and sign in. The Pi has to be
  told to listen on the network (the installer's first question), and a password is then required: Breezarr refuses to listen on
  the network without one.
- **Through an SSH tunnel:** nothing is opened to the network, and if you never set a password none is asked for, because only
  someone who can already log in to the Pi can reach it. (If a password is set, the page asks for it here too.) On Windows 10 or 11,
  in a terminal, with your own login and the Pi's IP address:

      ssh -N -L 8765:127.0.0.1:8765 YOUR-USER@YOUR-PI-ADDRESS

  After you type the password the window shows **nothing**. That is normal: it means the tunnel is open. Leave the window open and
  browse to http://127.0.0.1:8765. Closing the window closes the tunnel, and a restart of the Pi or your computer does too, so
  start it again when the page stops answering. If your own computer already runs Breezarr on 8765, use another number in front,
  for example `-L 9000:127.0.0.1:8765` and http://127.0.0.1:9000.

  **`Open_Breezarr_SSH_tunnel.bat`** does the same with instructions on screen. Copy it to your Windows PC (it is in the `install`
  folder of the download, and on the Releases page on its own) and double-click it, or run
  `Open_Breezarr_SSH_tunnel.bat YOUR-USER@YOUR-PI-ADDRESS`. To close the tunnel, close its window, or press Ctrl+C and answer Y when
  Windows asks "Terminate batch job" (that wording is Windows' own and cannot be changed from the file).

  Note that `127.0.0.1` in your browser means *your* computer: the tunnel is what carries the connection on to the Pi. If the
  tunnel is not open, nothing answers at that address, and if something else on your computer listens on that port you would be
  talking to that instead (that is what the second port number in the example is for).

## What is different from running on your own computer

- The HTFanControl folder is filled in for you (`/opt/HTFanControl`). Click **Check folder** to see that Breezarr may write there.
- Radarr and Kodi addresses are **as seen from the Pi**. `127.0.0.1` means the Pi itself, not your computer.
- Searching, downloading and importing all happen on the Pi. Nothing needs copying between devices.
- Files you download by hand are added from your browser: **Add Files** (or **Add downloaded files** under Downloads) opens a file
  chooser, and you can drag `.txt` and `.zip` files anywhere onto the page. They go into the Pi's `Import` folder and are checked
  as they arrive. The buttons that open windows on the Pi's own screen (**Locate**, **Open Folder**, **Collect manual downloads**) are hidden.
- With Kodi on another device, the check that leaves out stale library entries cannot see your movie files from the Pi, so it keeps
  every entry. Run Kodi's **Clean library** to get rid of stale ones.
- A small SD card: wind tracks are tiny, but zips with audio fingerprints are not. Tick **Lite import** if you do not use audio sync.
  An upload is refused if it would leave less than 50 MB free.

## The login

- Set or change it on the Pi with `breezarr --set-password` (this also signs everyone out). Forgotten? Run the same command.
  `breezarr --clear-password` removes it. A service that listens on the network then stops answering (and will not start again)
  until you set a new one, so removing the password can never leave Breezarr open.
- Only a salted, slow hash of the password is stored, in a file only the service's user can read. Sessions last 30 days after your
  last visit and are forgotten when Breezarr restarts. **Sign out** (top right) ends yours at once.
- After five wrong guesses in 15 minutes, that address has to wait. Wrong and successful sign-ins are written to the journal:
  `journalctl -u breezarr -f`.
- The connection is plain http, like HTFanControl's own page: on a home network that is usual, but do not expose Breezarr to the internet.
  If you want encryption, use the SSH tunnel.
- Breezarr only answers to addresses it recognises (IP addresses, one-word names, `.local`, `.lan`, `.home.arpa`). A name from your
  router such as `raspberrypi.fritz.box` gets a page saying so: add `BREEZARR_ALLOW_HOST=raspberrypi.fritz.box` to
  `/etc/breezarr.env` and run `sudo systemctl restart breezarr`.

## Without the installer

    python3 breezarr.py --set-password
    python3 breezarr.py --listen --no-browser

`--listen` answers on every network address; `--host ADDRESS` picks one. The same can be set with the environment variables
`BREEZARR_HOST`, `BREEZARR_PORT` and `BREEZARR_ALLOW_HOST`.

## If something does not work

- **Is it running?** `sudo systemctl status breezarr`. What it is doing, and who signed in: `journalctl -u breezarr -f`.
- **The address does not answer from your PC.** Did you choose network access in the installer? If not, run
  `sudo bash install/install.sh --network`. Otherwise check that you used the Pi's IP address and port 8765.
- **The tunnel address (127.0.0.1) stopped answering.** The tunnel closed, for instance after the Pi or your PC restarted. Open it again.
- **Breezarr cannot write to the folders.** Click **Check folder**: it says which folder and what to do.
- **HTFanControl itself does not start.** See the first section of this guide.
