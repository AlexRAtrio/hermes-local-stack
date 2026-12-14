#!/bin/sh
# Egress firewall for hermes-box, applied as root at container start.
# Allowed out: the internet, Docker's DNS resolver, and ollama-guard on the Windows host.
# Blocked: everything else on the host (Docker Desktop forwards host.docker.internal to every
# service on the laptop's 127.0.0.1), your home network, Tailscale devices, link-local/metadata.
# Hermes runs as uid 10000 without NET_ADMIN, so it can't change these rules.
set -eu
GUARD_PORT="${GUARD_PORT:-11435}"
HOST_IP="$(getent hosts host.docker.internal | awk '{print $1; exit}')"

ipt() { iptables -w "$@"; }
ipt -F OUTPUT
ipt -P OUTPUT ACCEPT
ipt -A OUTPUT -o lo -j ACCEPT
ipt -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
for ns in $(awk '/^nameserver/ {print $2}' /etc/resolv.conf); do
    ipt -A OUTPUT -d "$ns" -p udp --dport 53 -j ACCEPT
    ipt -A OUTPUT -d "$ns" -p tcp --dport 53 -j ACCEPT
done
if [ -n "$HOST_IP" ]; then
    ipt -A OUTPUT -d "$HOST_IP" -p tcp --dport "$GUARD_PORT" -j ACCEPT
fi
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16 \
           127.0.0.0/8 0.0.0.0/8 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4; do
    ipt -A OUTPUT -d "$net" -j REJECT --reject-with icmp-net-prohibited
done

# No IPv6 out at all (nothing here needs it, and it would sidestep the rules above).
if ip6tables -w -L OUTPUT >/dev/null 2>&1; then
    ip6tables -w -F OUTPUT
    ip6tables -w -A OUTPUT -o lo -j ACCEPT
    ip6tables -w -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    ip6tables -w -P OUTPUT DROP
fi
echo "[firewall] egress rules set (host ${HOST_IP:-?}:${GUARD_PORT} allowed, private ranges blocked)"
