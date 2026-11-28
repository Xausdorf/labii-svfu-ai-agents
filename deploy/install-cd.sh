#!/bin/bash
# Run from a reviewed, root-owned copy of this directory on the existing production host.
set -euo pipefail
test "$(id -u)" = 0
keyfile=${1:?Path to the dedicated Ed25519 public key}
[[ $(wc -l < "$keyfile") -eq 1 ]]
read -r keytype keydata _ < "$keyfile"
[[ $keytype == ssh-ed25519 && $keydata =~ ^[A-Za-z0-9+/]+=*$ ]]
ssh-keygen -lf "$keyfile" > /dev/null
/usr/bin/python3 -I -c 'from jwt import PyJWKClient; from cryptography.hazmat.primitives.asymmetric import rsa'
src=$(cd -- "$(dirname -- "$0")" && pwd)
base=/srv/teaching-assistant
lib=/usr/local/libexec/teaching-assistant
sshhome=/var/lib/teaching-assistant-release
old=$(readlink -e "$base/current")
test -r "$old/teaching_assistant/web.py"
getent passwd ta-release >/dev/null || useradd --system --user-group --no-create-home --home-dir "$sshhome" --shell /bin/sh ta-release
getent passwd ta-migrate >/dev/null || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin ta-migrate
[[ $(getent passwd ta-release | cut -d: -f6) == "$sshhome" ]]
install -d -m 0755 -o root -g root "$lib" "$sshhome" "$sshhome/.ssh"
install -m 0755 "$src/receive-release.py" "$lib/receive-release"
install -m 0644 "$src/backup.sh" "$lib/backup.sh"
install -m 0644 "$src/teaching-assistant-backup.service" "$src/teaching-assistant.service" "$src/teaching-assistant-migrate.service" /etc/systemd/system/
systemctl daemon-reload
install -d -m 0755 -o ta-release -g ta-release "$base/cd"
runuser -u ta-release -- mkdir -p "$base/cd/builds"
if [[ $(readlink "$base/current") != "$base/cd/live" ]]; then
    runuser -u ta-release -- ln -sfnT -- "$old" "$base/cd/live"
    ln -sfnT -- "$base/cd/live" "$base/current.cd-next"
    mv -Tf "$base/current.cd-next" "$base/current"
fi
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<'SUDOERS'
ta-release ALL=(root) NOPASSWD: /usr/bin/systemctl start teaching-assistant-backup.service, /usr/bin/systemctl start teaching-assistant-migrate.service, /usr/bin/systemctl restart teaching-assistant.service
SUDOERS
visudo -cf "$tmp"
install -o root -g root -m 0440 "$tmp" /etc/sudoers.d/teaching-assistant-release
printf 'restrict,command="%s/receive-release" %s %s\n' "$lib" "$keytype" "$keydata" > "$tmp"
install -o root -g root -m 0644 "$tmp" "$sshhome/.ssh/authorized_keys"
systemctl is-active teaching-assistant.service
