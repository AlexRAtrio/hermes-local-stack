# hermes-box: Hermes Agent + the hermes-delegate server, isolated from the Windows host.
# Built by docker-compose.yml at the repo root (context = repo root).
FROM nousresearch/hermes-agent:v0.23.5

USER root
# iptables: the egress firewall set by box/firewall.sh at start (needs NET_ADMIN, held only by root).
RUN apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends iptables && \
    rm -rf /var/lib/apt/lists/*

# The delegate server gets its own venv (the image's Hermes venv is sealed).
COPY box/requirements.txt /app/requirements.txt
RUN /usr/local/bin/python3 -m venv /app/.venv && \
    /app/.venv/bin/pip install --no-cache-dir -r /app/requirements.txt

COPY jobs.py server.py usage.py backends.py blablador_guard.py anthropic_guard.py /app/
COPY --chmod=0755 box/entrypoint.sh box/firewall.sh /app/box/
# Root-only: Hermes (uid 10000) can't read the server's code, task history or results.
RUN chmod 0700 /app
# Hermes plugin: open and old chats follow the backend selected in hermes-console (root-owned, like Hermes itself).
COPY box/follow-backend /opt/hermes/plugins/follow-backend

ENV DELEGATE_HOST=0.0.0.0 \
    DELEGATE_TOKEN_FILE=/app/data/token \
    DELEGATE_DATA=/app/data \
    DELEGATE_PROMPT_DIR=/var/lib/delegate-prompts \
    DELEGATE_WORKDIR=/opt/data/workspace \
    HERMES_HOME=/opt/data \
    HERMES_BIN=/opt/hermes/.venv/bin/hermes \
    HERMES_RUN_AS="setpriv --reuid=hermes --regid=hermes --init-groups -- env --chdir=/opt/data/workspace" \
    OLLAMA_URL=http://host.docker.internal:11435
# Hermes's own python3 is a sealed venv without pip. A "work" venv (created at start in Hermes's
# home, so packages it installs persist) comes first, so python3 / pip just work for its code.
ENV PATH="/opt/data/.venvs/work/bin:${PATH}"

EXPOSE 8765
ENTRYPOINT ["/app/box/entrypoint.sh"]
