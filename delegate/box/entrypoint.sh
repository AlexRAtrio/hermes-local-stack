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

# approvals.single_query_mode for one-shot runs (see docker-compose.yml), as the hermes user like `hermes config set`.
case "${HERMES_ONESHOT_APPROVALS:-}" in
    approve|deny) s6-setuidgid hermes env HOME=/opt/data /opt/hermes/.venv/bin/hermes config set                       approvals.single_query_mode "$HERMES_ONESHOT_APPROVALS" >/dev/null 2>&1                   || echo "[delegate] couldn't set approvals.single_query_mode" ;;
esac

# No automatic chat titles: the title request runs in parallel with a new chat's first turn, and with one
# Ollama slot the two keep swapping the model's cache. That swap crashed Ollama's runner (a "CUDA error:
# out of memory" while saving the prompt cache) and made every new chat re-read its ~7K-token
# instructions from scratch: ~80 s before the first word instead of ~4 s.
s6-setuidgid hermes env HOME=/opt/data /opt/hermes/.venv/bin/hermes config set \
    auxiliary.title_generation.enabled false >/dev/null 2>&1 \
    || echo "[delegate] couldn't turn off title generation"

if [ ! -s "$DELEGATE_TOKEN_FILE" ]; then
    echo "[delegate] no token yet: run push-token.ps1 on Windows; waiting..."
    while [ ! -s "$DELEGATE_TOKEN_FILE" ]; do sleep 5; done
fi
chmod 0600 "$DELEGATE_TOKEN_FILE"

exec setpriv --bounding-set=-all,+setuid,+setgid,+kill --inh-caps=-all \
    /app/.venv/bin/python /app/server.py
