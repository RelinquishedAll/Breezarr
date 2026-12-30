#!/usr/bin/env bash
# Install Breezarr as a service next to HTFanControl, on a Raspberry Pi or other Debian-style Linux.
#
#   sudo bash install/install.sh              install or update (asks a few questions)
#   sudo bash install/install.sh --uninstall  remove the service (your wind tracks and settings are kept)
#
# Options (to skip the questions):
#   --htfc DIR       where HTFanControl is installed (default /opt/HTFanControl)
#   --user NAME      run Breezarr as this user (default: the owner of the HTFanControl folders)
#   --port N         the port (default 8765)
#   --network        let other devices on your network open Breezarr (asks for a password)
#   --local-only     only this device; use an SSH tunnel from your own computer
#   --yes            do not ask; use the defaults for anything not given above
#
# What it does: copies Breezarr to /opt/Breezarr, makes sure it may write to HTFanControl's Import and
# windtracks folders, keeps its settings in /var/lib/breezarr, installs the "breezarr" command and a
# systemd service, and starts it. It is safe to run again to update.
set -eu

INSTALL_DIR="${INSTALL_DIR:-/opt/Breezarr}"
DATA_DIR="${DATA_DIR:-/var/lib/breezarr}"
CONFIG_FILE="${CONFIG_FILE:-/etc/breezarr.env}"
UNIT_FILE="${UNIT_FILE:-/etc/systemd/system/breezarr.service}"
COMMAND_FILE="${COMMAND_FILE:-/usr/local/bin/breezarr}"
NO_SYSTEMD="${NO_SYSTEMD:-}"         # set to 1 to skip systemctl (used by the tests)
HTFC_DIR="/opt/HTFanControl"
RUN_USER=""
PORT=8765
PORT_GIVEN=""                        # set when --port is used, so an update knows not to keep the old port
NETWORK=""                           # "", "yes" or "no": empty means ask (or, on an update, keep what is set)
ASSUME_YES=""
UNINSTALL=""

say()  { printf '%s\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --htfc)       [ $# -ge 2 ] || fail "--htfc needs a folder"; HTFC_DIR="$2"; shift ;;
    --user)       [ $# -ge 2 ] || fail "--user needs a name"; RUN_USER="$2"; shift ;;
    --port)       [ $# -ge 2 ] || fail "--port needs a number"; PORT="$2"; PORT_GIVEN=1; shift ;;
    --network)    NETWORK=yes ;;
    --local-only) NETWORK=no ;;
    --yes|-y)     ASSUME_YES=1 ;;
    --uninstall)  UNINSTALL=1 ;;
    -h|--help)    sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)            fail "unknown option: $1 (try --help)" ;;
  esac
  shift
done

[ "$(id -u)" -eq 0 ] || fail "please run this with sudo:  sudo bash install/install.sh"

# Settings from an earlier install, if there is one. Running this again to update keeps them, unless an option
# on the command line says otherwise. Anything unreadable or out of range is ignored rather than trusted.
OLD_PORT=""; OLD_NETWORK=""; OLD_ALLOW=""
if [ -f "$CONFIG_FILE" ]; then
  OLD_PORT="$(sed -n 's/^BREEZARR_PORT=\([0-9]\{1,5\}\)[[:space:]]*$/\1/p' "$CONFIG_FILE" | tail -n 1)"
  { [ -n "$OLD_PORT" ] && [ "$OLD_PORT" -ge 1 ] && [ "$OLD_PORT" -le 65535 ]; } 2>/dev/null || OLD_PORT=""
  if grep -q '^BREEZARR_HOST=' "$CONFIG_FILE"; then OLD_NETWORK=yes; else OLD_NETWORK=no; fi
  OLD_ALLOW="$(sed -n 's/^BREEZARR_ALLOW_HOST=//p' "$CONFIG_FILE" | tail -n 1)"
  [ -n "$PORT_GIVEN" ] || [ -z "$OLD_PORT" ] || PORT="$OLD_PORT"
fi

case "$PORT" in ''|*[!0-9]*) fail "the port must be a number";; esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || fail "the port must be between 1 and 65535"

systemctl_do() { [ -n "$NO_SYSTEMD" ] || systemctl "$@"; }

# Ask a yes/no question. $1 = question, $2 = default (y or n). With --yes the default is taken.
ask_yes() {
  [ -z "$ASSUME_YES" ] || { [ "$2" = y ]; return; }
  [ -t 0 ] || fail "this needs answers, but there is no terminal. Add --yes (and --network or --local-only)."
  local hint="[Y/n]"; [ "$2" = y ] || hint="[y/N]"
  local reply; read -r -p "$1 $hint " reply
  case "${reply:-$2}" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

# ---- uninstall -----------------------------------------------------------------------------

if [ -n "$UNINSTALL" ]; then
  systemctl_do disable --now breezarr 2>/dev/null || true
  rm -f "$UNIT_FILE" "$COMMAND_FILE"
  rm -rf "$INSTALL_DIR"
  systemctl_do daemon-reload 2>/dev/null || true
  say "Breezarr was removed. Its settings ($DATA_DIR, $CONFIG_FILE) and your wind tracks were left alone."
  exit 0
fi

# ---- check what we have to work with ------------------------------------------------------------

SOURCE="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$SOURCE/breezarr.py" ] && [ -d "$SOURCE/breezarr" ] || fail "run this from the unpacked Breezarr folder (breezarr.py was not found in $SOURCE)"
command -v python3 >/dev/null || fail "python3 is not installed. Install it with:  sudo apt install python3"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || fail "Breezarr needs Python 3.8 or newer."
PYTHON="$(command -v python3)"
[ -f "$HTFC_DIR/HTFanControl" ] || fail "HTFanControl was not found in $HTFC_DIR. Install it first, or give its folder with --htfc."

# ---- who runs it -------------------------------------------------------------------------------

if [ -z "$RUN_USER" ]; then
  # The owner of the windtracks folder (or of HTFanControl's folder) can already write there.
  target="$HTFC_DIR/windtracks"; [ -d "$target" ] || target="$HTFC_DIR"
  RUN_USER="$(stat -c %U "$target")"
fi
if [ "$RUN_USER" = root ]; then
  # HTFanControl's files belong to root. Do not run a web page as root: use a user of its own, and give it
  # write access to just the two folders it needs.
  RUN_USER=breezarr
fi
if ! id "$RUN_USER" >/dev/null 2>&1; then
  command -v useradd >/dev/null || fail "cannot create the user $RUN_USER (useradd is missing). Create it, or pass --user."
  useradd --system --no-create-home --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$RUN_USER"
  say "Created the user $RUN_USER."
fi
RUN_GROUP="$(id -gn "$RUN_USER")"

# ---- network or this device only ---------------------------------------------------------------------

if [ -z "$NETWORK" ] && [ -n "$OLD_NETWORK" ]; then
  NETWORK="$OLD_NETWORK"
  say ""
  say "Keeping the settings from the earlier install (port $PORT, $( [ "$NETWORK" = yes ] && echo "open to your network" || echo "this device only (SSH tunnel)" ))."
  say "To change them, add --network or --local-only, and --port N."
fi

if [ -z "$NETWORK" ]; then
  say ""
  say "Breezarr can be opened from your own computer in two ways:"
  say "  1. Over your network: type http://this-device:$PORT into any browser on your network and sign in."
  say "     The connection is plain HTTP, which is fine at home. It needs a username and password (you set them next)."
  say "  2. Through an SSH tunnel only: nothing is opened to the network and there is nothing to sign in to."
  say "     Each time, you first start a tunnel from your computer (the last lines of this install show how)."
  say ""
  say "Make Breezarr accessible to the rest of your network?"
  say "(Allows connections over HTTP on your local network. Requires setting a password.)"
  if ask_yes "Allow it?" y; then NETWORK=yes; else NETWORK=no; fi
fi

# ---- install the files ---------------------------------------------------------------------------------

systemctl_do stop breezarr 2>/dev/null || true
mkdir -p "$INSTALL_DIR"
rm -rf "$INSTALL_DIR/breezarr"
cp -r "$SOURCE/breezarr" "$SOURCE/breezarr.py" "$INSTALL_DIR/"
for extra in LICENSE README.md; do [ ! -f "$SOURCE/$extra" ] || cp "$SOURCE/$extra" "$INSTALL_DIR/"; done
find "$INSTALL_DIR" -name __pycache__ -prune -exec rm -rf {} +
"$PYTHON" -m compileall -q "$INSTALL_DIR" || true      # the service user may not write here, so compile once now
chown -R root:root "$INSTALL_DIR"
chmod -R go-w "$INSTALL_DIR"

mkdir -p "$DATA_DIR"
chown "$RUN_USER:$RUN_GROUP" "$DATA_DIR"
chmod 700 "$DATA_DIR"

# ---- let it write to HTFanControl's folders -----------------------------------------------------------

# True if RUN_USER cannot write to this folder, or to something inside it (an old track owned by someone else).
lacks_access() {
  if command -v runuser >/dev/null 2>&1; then
    if runuser -u "$RUN_USER" -- sh -c 'test -w "$1" && test -x "$1" && [ -z "$(find "$1" ! -writable -print -quit)" ]' sh "$1"; then
      return 1
    fi
    return 0
  fi
  [ "$(stat -c %U "$1")" != "$RUN_USER" ]
}

need_access=""
for folder in Import windtracks; do
  mkdir -p "$HTFC_DIR/$folder"
  if lacks_access "$HTFC_DIR/$folder"; then need_access=1; fi
done
if [ -n "$need_access" ]; then
  # Keep the owner as it is (HTFanControl keeps reading its tracks); add write access for Breezarr's group.
  for folder in Import windtracks; do
    chgrp -R "$RUN_GROUP" "$HTFC_DIR/$folder"
    chmod -R g+rwX "$HTFC_DIR/$folder"
    find "$HTFC_DIR/$folder" -type d -exec chmod g+s {} +      # new files keep that group
  done
  say "Gave $RUN_USER write access to $HTFC_DIR/Import and $HTFC_DIR/windtracks."
fi

# ---- the breezarr command ----------------------------------------------------------------------------------

cat > "$COMMAND_FILE" <<COMMAND
#!/bin/sh
# Runs a Breezarr command as the service's user, with the service's settings. Try:  breezarr --set-password
if [ "\$(id -un)" = "$RUN_USER" ]; then
  BREEZARR_DATA="$DATA_DIR" exec "$PYTHON" "$INSTALL_DIR/breezarr.py" "\$@"
fi
if command -v sudo >/dev/null 2>&1; then
  exec sudo -u "$RUN_USER" -H env BREEZARR_DATA="$DATA_DIR" "$PYTHON" "$INSTALL_DIR/breezarr.py" "\$@"
fi
exec runuser -u "$RUN_USER" -- env BREEZARR_DATA="$DATA_DIR" "$PYTHON" "$INSTALL_DIR/breezarr.py" "\$@"
COMMAND
chmod 755 "$COMMAND_FILE"

# ---- the login, if the network may use it ------------------------------------------------------------------------

has_login() { [ -s "$DATA_DIR/credentials.json" ]; }
if [ "$NETWORK" = yes ]; then
  if has_login; then
    say ""
    ask_yes "A login already exists. Keep it?" y || rm -f "$DATA_DIR/credentials.json"
  fi
  if ! has_login; then
    if [ -t 0 ]; then
      say ""
      say "Choose the username and password for signing in to Breezarr:"
      until has_login; do "$COMMAND_FILE" --set-password || say "Let's try again."; done
    else
      say "No password could be asked for (no terminal), so Breezarr will only listen on this device for now."
      NETWORK=no
      say "To open it to your network later, run this installer again from a terminal:  sudo bash install/install.sh --network"
    fi
  fi
fi

# ---- settings and service -------------------------------------------------------------------------------------------

{
  echo "# Settings for the Breezarr service. After changing this:  sudo systemctl restart breezarr"
  echo "BREEZARR_PORT=$PORT"
  if [ "$NETWORK" = yes ]; then
    echo "# Listen on the network. This needs a password (breezarr --set-password)."
    echo "BREEZARR_HOST=0.0.0.0"
  else
    echo "# Only this device. Use an SSH tunnel, or set BREEZARR_HOST=0.0.0.0 (after breezarr --set-password)."
    echo "#BREEZARR_HOST=0.0.0.0"
  fi
  echo "# Other names this device is reached by, separated by commas (an IP address or name like raspberrypi.local needs nothing)."
  if [ -n "$OLD_ALLOW" ]; then
    echo "BREEZARR_ALLOW_HOST=$OLD_ALLOW"
  else
    echo "#BREEZARR_ALLOW_HOST=raspberrypi.fritz.box"
  fi
} > "$CONFIG_FILE"
chmod 644 "$CONFIG_FILE"

cat > "$UNIT_FILE" <<UNIT
[Unit]
Description=Breezarr: wind tracks for HTFanControl
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
Group=$RUN_GROUP
Environment=BREEZARR_DATA=$DATA_DIR
EnvironmentFile=-$CONFIG_FILE
WorkingDirectory=$INSTALL_DIR
ExecStart=$PYTHON $INSTALL_DIR/breezarr.py --no-browser
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT

systemctl_do daemon-reload
systemctl_do enable breezarr >/dev/null 2>&1 || true
systemctl_do restart breezarr
if [ -z "$NO_SYSTEMD" ]; then
  sleep 3
  if ! systemctl is-active --quiet breezarr; then
    journalctl -u breezarr -n 15 --no-pager 2>/dev/null || true
    fail "the service did not start. The lines above say why; fix that, then run this again."
  fi
fi

# ---- what now -------------------------------------------------------------------------------------------------------------

HOST_NAME="$(hostname)"
ADDRESS="$(hostname -I 2>/dev/null | awk '{print $1}')"
say ""
say "Breezarr is installed and running."
say ""
if [ "$NETWORK" = yes ]; then
  say "Open it from any computer or phone on your network:"
  [ -z "$ADDRESS" ] || say "    http://$ADDRESS:$PORT"
  say "    http://$HOST_NAME:$PORT        (or http://$HOST_NAME.local:$PORT)"
  say "Sign in with the username and password you just chose."
else
  TUNNEL_TO="${ADDRESS:-$HOST_NAME}"
  say "It listens on this device only. To use it from your own computer, open an SSH tunnel and leave it open:"
  say "    ssh -N -L $PORT:127.0.0.1:$PORT ${SUDO_USER:-${USER:-pi}}@$TUNNEL_TO"
  say "Enter the password for that user. After that the window shows nothing: that means the tunnel is open."
  say "Then open http://127.0.0.1:$PORT in your browser. Closing the window closes the tunnel."
  say "(On Windows, Open_Breezarr_SSH_tunnel.bat does this with instructions on screen. It is in the install folder.)"
  say ""
  say "To open Breezarr to the rest of your network instead, run this again with --network:"
  say "    sudo bash install/install.sh --network"
fi
say ""
say "In Breezarr, the HTFanControl folder is $HTFC_DIR. Radarr and Kodi addresses are as seen from this device."
say ""
say "Handy commands:"
say "    breezarr --set-password          change the username or password"
say "    sudo systemctl status breezarr   is it running?"
say "    journalctl -u breezarr -f        what it is doing (and who signed in)"
say "    sudo bash install/install.sh     update after unpacking a newer version"
