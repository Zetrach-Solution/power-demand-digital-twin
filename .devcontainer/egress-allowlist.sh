#!/usr/bin/env bash
# The agent sandbox's egress allowlist (RUNBOOK.md, "Agent sandbox"): the container may reach only the hosts below, and nothing else.
#
#   sudo /usr/local/bin/egress-allowlist.sh     (devcontainer.json runs it at every start; dev may run it again to refresh the addresses)
#
# The allowlist is the two arrays just below, and nothing else: GitHub's published address ranges (https://api.github.com/meta, the keys in
# GITHUB_META_KEYS) and the addresses the names in ALLOWED_NAMES resolve to now. To change it, edit an array, change the agreed list in
# tests/unit/test_devcontainer.py in the same pull request, and rebuild the container: the image holds a root-owned copy of this file, so an
# agent inside cannot edit what root runs.
#
# The runner pool's image (the `runner` stage of the Dockerfile; RUNBOOK.md, "Runner pool on ESI") adds one list, and only there: when
# RUNNER_PROFILE_FILE is a root-owned file that says `runner`, the names GitHub publishes for a self-hosted runner (the meta's
# domains.<RUNNER_META_DOMAINS>, wildcards left out) are allowed too, each by the addresses it resolves to now; a name that resolves to
# nothing is skipped and counted. The sandbox stage has no such file and `dev` cannot write one, so the sandbox's list stays the two arrays.
#
# In the runner pool the meta comes from the scaler's copy, not from api.github.com: unauthenticated, /meta counts against GitHub's 60
# requests an hour for one address, which every container of the ESI server shares, and on 2026-12-04 the pool's starts spent it and every
# container exited here. When the runner profile holds and GITHUB_META_FILE is a root-owned plain file (the read-only mount
# orchestration/runners/scaler.py gives every runner: it reads /meta with its App token and keeps the copy fresh within the hour), the meta
# is read from it and checked as the answer would be; otherwise, as in the sandbox, it is read from https://api.github.com/meta. The path
# is fixed, not taken from the environment, which sudo resets. The summary's first line names the source.
#
# The runner pool's database runners (label esi-db) add one destination more, and only they: when the runner profile holds and
# DATABASE_DIR is a root-owned folder (the read-only mount orchestration/runners/scaler.py gives those runners alone: rootless Docker shows
# the account that started the container as root, and `dev` cannot make a folder in root's /etc/pgdt), TCP to DATABASE_PORT of the
# addresses DATABASE_HOST resolves to now (the development database on the docker network pgdt-dev, which only those runners join) is
# allowed, by its own rule, not through the ipset, so no other port of that address opens. A name that resolves to nothing (the database
# is stopped) adds no rule and is said: the job's first step, which must reach the database as pgdt_ci_ro, then fails by name.
#
# What it does, in order. Everything is gathered first (the GitHub ranges, the names' addresses, the resolvers in /etc/resolv.conf), so a
# failure there changes no rule. Then it saves Docker's embedded-DNS NAT rules (127.0.0.11), flushes every other rule, puts those back, and
# allows loopback, DNS to the container's own resolvers, replies to traffic already allowed, and the allowlist (one ipset). The policy of
# INPUT, FORWARD and OUTPUT is DROP, and the rest of OUTPUT is REJECTed so a refused connection fails at once instead of timing out. The host's
# LAN is not allowed: no rule names the gateway or its subnet.
#
# IPv6 fails closed. devcontainer.json starts the container with IPv6 disabled (net.ipv6.conf.all.disable_ipv6=1). If IPv6 is still on,
# ip6tables must set DROP policies, or the script exits non-zero: it never goes on with IPv6 egress open.
#
# It ends with a self-check: a host not on the list (example.com) must fail and api.anthropic.com must answer, or it exits non-zero and
# the container's start fails with it. A CDN can move a name to new addresses; running the script again resolves the names afresh.
set -euo pipefail

ALLOWED_NAMES=(
  api.anthropic.com
  pypi.org
  files.pythonhosted.org
  registry.npmjs.org
  hub.getdbt.com          # dbt's package registry, for `dbt deps` of decision 0059's packages: its index names each package's tarball
  codeload.github.com     # where that index points the tarballs; its address is in none of GitHub's published meta ranges
)
GITHUB_META_KEYS=(web api git)
RUNNER_PROFILE_FILE=/etc/pgdt/egress-profile
RUNNER_META_DOMAINS=actions_inbound.full_domains
RUNNER_PROBE=broker.actions.githubusercontent.com
GITHUB_META_FILE=/etc/pgdt/github-meta.json
DATABASE_DIR=/etc/pgdt/ci-ro
DATABASE_HOST=pgdt-dev-db
DATABASE_PORT=5432

IPSET_NAME=pgdt-egress
DENIED_PROBE=example.com
ALLOWED_PROBE=api.anthropic.com
IPV4_CIDR='^([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?$'
HOST_NAME='^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'

die() { echo "egress-allowlist: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run as root: sudo /usr/local/bin/egress-allowlist.sh"

# ---- 1. gather (no rule changes yet) ----------------------------------------------------------------------------------------------------

runner=no
if [ -f "$RUNNER_PROFILE_FILE" ] && [ "$(stat -c %u "$RUNNER_PROFILE_FILE")" = 0 ] && [ "$(tr -d '[:space:]' < "$RUNNER_PROFILE_FILE")" = runner ]; then
  runner=yes
fi

if [ "$runner" = yes ] && [ -f "$GITHUB_META_FILE" ] && [ ! -L "$GITHUB_META_FILE" ] && [ "$(stat -c %u "$GITHUB_META_FILE")" = 0 ]; then
  meta_source="the scaler's copy"
  meta="$(cat "$GITHUB_META_FILE")" || die "cannot read $GITHUB_META_FILE"
else
  meta_source="api.github.com"
  meta="$(curl -fsS --connect-timeout 10 --max-time 30 https://api.github.com/meta)" || die "cannot read https://api.github.com/meta"
fi
jq -e 'type == "object"' >/dev/null 2>&1 <<<"$meta" || die "the meta from $meta_source is not a JSON object"
jq_keys="$(printf '.%s[],' "${GITHUB_META_KEYS[@]}")"
mapfile -t github_ranges < <(jq -r "${jq_keys%,}" <<<"$meta" | grep -Ev ':' | sort -u)
[ "${#github_ranges[@]}" -gt 0 ] || die "the meta from $meta_source gave no IPv4 range for: ${GITHUB_META_KEYS[*]}"
for r in "${github_ranges[@]}"; do
  [[ "$r" =~ $IPV4_CIDR ]] || die "the meta from $meta_source gave an entry that is not an IPv4 range: $r"
done

declare -A name_addresses=()
for name in "${ALLOWED_NAMES[@]}"; do
  addrs="$(dig +short +time=5 +tries=2 A "$name" | grep -E "$IPV4_CIDR" | sort -u | tr '\n' ' ' || true)"
  [ -n "$addrs" ] || die "$name resolves to no IPv4 address"
  name_addresses["$name"]="$addrs"
done

declare -A runner_addresses=()
runner_skipped=0
if [ "$runner" = yes ]; then
  mapfile -t runner_names < <(jq -r ".domains.${RUNNER_META_DOMAINS}[]" <<<"$meta" | grep -v '[*]' | sort -u)
  [ "${#runner_names[@]}" -gt 0 ] || die "the meta from $meta_source gave no name under domains.$RUNNER_META_DOMAINS"
  for name in "${runner_names[@]}"; do
    [[ "$name" =~ $HOST_NAME ]] || die "the meta from $meta_source gave an entry that is not a host name: $name"
    addrs="$(dig +short +time=3 +tries=1 A "$name" | grep -E "$IPV4_CIDR" | sort -u | tr '\n' ' ' || true)"
    if [ -n "$addrs" ]; then runner_addresses["$name"]="$addrs"; else runner_skipped=$((runner_skipped + 1)); fi
  done
  [ "${#runner_addresses[@]}" -gt 0 ] || die "no name under domains.$RUNNER_META_DOMAINS resolves to an IPv4 address"
fi
database=no
database_addresses=""
if [ "$runner" = yes ] && [ -d "$DATABASE_DIR" ] && [ ! -L "$DATABASE_DIR" ] && [ "$(stat -c %u "$DATABASE_DIR")" = 0 ]; then
  database=yes
  database_addresses="$(dig +short +time=3 +tries=2 A "$DATABASE_HOST" | grep -E "$IPV4_CIDR" | grep -Ev '/' | sort -u | tr '\n' ' ' || true)"
fi

mapfile -t resolvers < <(awk '$1 == "nameserver" {print $2}' /etc/resolv.conf | grep -E "$IPV4_CIDR" | sort -u || true)
[ "${#resolvers[@]}" -gt 0 ] || die "/etc/resolv.conf names no IPv4 nameserver"

# ---- 2. flush, keeping Docker's embedded DNS --------------------------------------------------------------------------------------------

docker_dns="$(iptables-save -t nat | grep -E '^-A .*127\.0\.0\.11' || true)"

iptables -F
iptables -X
iptables -t nat -F
iptables -t nat -X
iptables -t mangle -F
iptables -t mangle -X
ipset destroy "$IPSET_NAME" 2>/dev/null || true

if [ -n "$docker_dns" ]; then
  iptables -t nat -N DOCKER_OUTPUT 2>/dev/null || true
  iptables -t nat -N DOCKER_POSTROUTING 2>/dev/null || true
  while IFS= read -r line; do
    read -ra rule <<<"$line"
    iptables -t nat "${rule[@]}"
  done <<<"$docker_dns"
fi

# ---- 3. the allowlist -------------------------------------------------------------------------------------------------------------------

ipset create "$IPSET_NAME" hash:net family inet \
  || die "cannot create an ipset: the host kernel needs the ip_set and xt_set modules loaded (ask the server's administrator)"
for r in "${github_ranges[@]}"; do
  ipset add -exist "$IPSET_NAME" "$r"
done
for name in "${ALLOWED_NAMES[@]}"; do
  for a in ${name_addresses[$name]}; do
    ipset add -exist "$IPSET_NAME" "$a"
  done
done
for name in "${!runner_addresses[@]}"; do
  for a in ${runner_addresses[$name]}; do
    ipset add -exist "$IPSET_NAME" "$a"
  done
done

# ---- 4. the rules -----------------------------------------------------------------------------------------------------------------------

iptables -A INPUT -i lo -j ACCEPT
iptables -A OUTPUT -o lo -j ACCEPT
for ns in "${resolvers[@]}"; do
  iptables -A OUTPUT -d "$ns" -p udp --dport 53 -j ACCEPT
  iptables -A OUTPUT -d "$ns" -p tcp --dport 53 -j ACCEPT
done
iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -m set --match-set "$IPSET_NAME" dst -j ACCEPT
for a in $database_addresses; do
  iptables -A OUTPUT -d "$a" -p tcp --dport "$DATABASE_PORT" -j ACCEPT
done

iptables -P INPUT DROP
iptables -P FORWARD DROP
iptables -P OUTPUT DROP
iptables -A OUTPUT -j REJECT --reject-with icmp-admin-prohibited

ipv6_disabled="$(cat /proc/sys/net/ipv6/conf/all/disable_ipv6 2>/dev/null || echo 1)"    # no such file: the kernel has no IPv6
if [ "$ipv6_disabled" != 1 ]; then
  { ip6tables -F && ip6tables -X \
      && ip6tables -A INPUT -i lo -j ACCEPT && ip6tables -A OUTPUT -o lo -j ACCEPT \
      && ip6tables -P INPUT DROP && ip6tables -P FORWARD DROP && ip6tables -P OUTPUT DROP \
      && ip6tables -A OUTPUT -j REJECT; } \
    || die "IPv6 is enabled and ip6tables cannot set DROP policies, so IPv6 egress would be open: start the container with --sysctl=net.ipv6.conf.all.disable_ipv6=1"
fi

# ---- 5. self-check ----------------------------------------------------------------------------------------------------------------------

if curl -s -o /dev/null --connect-timeout 5 --max-time 10 "https://$DENIED_PROBE"; then
  die "self-check failed: $DENIED_PROBE is reachable, so the allowlist does not hold"
fi
if ! curl -s -o /dev/null --connect-timeout 10 --max-time 20 "https://$ALLOWED_PROBE"; then
  die "self-check failed: $ALLOWED_PROBE is not reachable"
fi
if [ "$runner" = yes ] && ! curl -s -o /dev/null --connect-timeout 10 --max-time 20 "https://$RUNNER_PROBE"; then
  die "self-check failed: $RUNNER_PROBE is not reachable"
fi
echo "egress-allowlist: egress limited to GitHub (${GITHUB_META_KEYS[*]}: ${#github_ranges[@]} ranges, from $meta_source) and ${ALLOWED_NAMES[*]}"
if [ "$runner" = yes ]; then
  echo "egress-allowlist: runner profile: ${#runner_addresses[@]} names of domains.$RUNNER_META_DOMAINS allowed, $runner_skipped that resolve to nothing skipped"
fi
if [ "$database" = yes ] && [ -n "$database_addresses" ]; then
  echo "egress-allowlist: database runner: $DATABASE_HOST ($database_addresses) on TCP $DATABASE_PORT allowed"
elif [ "$database" = yes ]; then
  echo "egress-allowlist: database runner: $DATABASE_HOST resolves to no IPv4 address (is the database running?): no rule added" >&2
fi
