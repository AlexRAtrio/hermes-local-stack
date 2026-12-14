#!/bin/sh
# Starts hermes-box with the Hermes Webapp (the browser Desktop) kept up.
# Mounted read-only by docker-compose.yml and used as the entrypoint, so trying the Webapp needs no image
# rebuild; the normal start-up (/app/box/entrypoint.sh) runs unchanged.
#
# Clients (Claude's delegated tasks, the console chat) start the gateway on demand with --idle-exit. The
# Webapp lives on that gateway, so once the container is up this starts it with `hermes gateway ensure`,
# which never arms the idle exit. gateway.unmanaged_idle_exit_seconds: 0 in config.yaml also keeps a
# client-started gateway up. The webapp.* settings and the sign-in (dashboard.basic_auth) are in
# /opt/data/config.yaml.
set -eu
# Double fork: the helper is re-parented to docker-init, which reaps it (the entrypoint's exec'd server won't).
( (
    # Wait for the entrypoint's set-up (firewall, Hermes bootstrap, token) and the delegate server.
    for _ in $(seq 1 120); do
        if [ -s /app/data/token ] && /usr/local/bin/python3 - <<'EOF' 2>/dev/null
import socket; socket.create_connection(("127.0.0.1", 8765), 1).close()
EOF
        then break; fi
        sleep 2
    done
    cd /opt/data/workspace
    /command/s6-setuidgid hermes env HOME=/opt/data /opt/hermes/.venv/bin/hermes gateway ensure >/dev/null 2>&1 \
        && echo "[webapp] gateway ensured (Webapp on port 9120)" \
        || echo "[webapp] couldn't start the gateway; the Webapp comes up with the first chat"
) & )
exec /app/box/entrypoint.sh
