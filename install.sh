#!/usr/bin/env bash
# Studio installer: run ONCE, as root, on a fresh Ubuntu 24.04 server (4 GB memory or more).
#
#   curl -fsSLo studio-install.sh https://raw.githubusercontent.com/salmankhanvirk-a11y/studio-kit/main/install.sh
#   bash studio-install.sh
#
# It installs the basics, downloads the studio kit to /opt/studio-kit, then starts the setup
# wizard. The wizard can be stopped and resumed at any time: type   studio-setup   to continue.
set -euo pipefail
KIT_REPO="${KIT_REPO:-salmankhanvirk-a11y/studio-kit}"
KIT_TARBALL="${KIT_TARBALL:-https://github.com/${KIT_REPO}/archive/refs/heads/main.tar.gz}"

[ "$(id -u)" = 0 ] || { echo "Please run this as root:  sudo bash $0"; exit 1; }
. /etc/os-release 2>/dev/null || true
[ "${ID:-}" = ubuntu ] || echo "Note: this was written for Ubuntu 24.04; you are on ${PRETTY_NAME:-an unknown system}."
mem_mb="$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)"
if [ "$mem_mb" -lt 3500 ]; then
    echo "This server has ${mem_mb} MB of memory. Claude Code and Codex need at least 4 GB."
    echo "Pick a bigger server (4 GB or more) and run this again."
    exit 1
fi

echo "Installing the basics (a minute or two)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl ca-certificates tar tmux git jq python3 sudo >/dev/null

echo "Downloading the studio kit..."
rm -rf /opt/studio-kit.new
mkdir -p /opt/studio-kit.new
if [ -n "${KIT_LOCAL:-}" ]; then
    cp -a "$KIT_LOCAL"/. /opt/studio-kit.new/            # testing: use a local copy of the kit
else
    curl -fsSL "$KIT_TARBALL" | tar xz -C /opt/studio-kit.new --strip-components=1
fi
[ -f /opt/studio-kit.new/setup/wizard.sh ] || { echo "The download looks wrong (no setup/wizard.sh). Try again."; exit 1; }
rm -rf /opt/studio-kit && mv /opt/studio-kit.new /opt/studio-kit
install -m 755 /opt/studio-kit/setup/studio-setup /usr/local/bin/studio-setup
install -m 755 /opt/studio-kit/setup/studio-doctor /usr/local/bin/studio-doctor

if [ "${STUDIO_CI:-0}" = 1 ]; then
    exec bash /opt/studio-kit/setup/wizard.sh
fi
echo "Starting the setup wizard. If your connection drops, reconnect and type:  studio-setup"
sleep 2
exec /usr/local/bin/studio-setup
