#!/bin/sh
# hermes-box start-up, as root:
#   1. egress firewall
#   2. Hermes's own bootstrap (data-volume ownership, first-boot config), as the image does
#   3. the delegate server, as root but with only the capabilities it needs to start Hermes
#      as uid 10000 (setuid/setgid) and stop it (kill). Hermes itself runs with none.
set -eu
/app/box/firewall.sh

export PATH="/command:/package/admin/s6/command:$PATH"
/opt/hermes/docker/stage2-hook.sh

install -d -m 0700 /app/data
install -d -m 0711 "$DELEGATE_PROMPT_DIR"           # Hermes can read a prompt it is given, not list them
install -d -m 0755 -o hermes -g hermes "$DELEGATE_WORKDIR"
if [ ! -x /opt/data/.venvs/work/bin/python ]; then   # Python with pip for the code Hermes writes
    s6-setuidgid hermes /usr/local/bin/python3 -m venv /opt/data/.venvs/work
fi

if [ ! -s "$DELEGATE_TOKEN_FILE" ]; then
    echo "[delegate] no token yet: run push-token.ps1 on Windows; waiting..."
    while [ ! -s "$DELEGATE_TOKEN_FILE" ]; do sleep 5; done
fi
chmod 0600 "$DELEGATE_TOKEN_FILE"

exec setpriv --bounding-set=-all,+setuid,+setgid,+kill --inh-caps=-all \
    /app/.venv/bin/python /app/server.py
