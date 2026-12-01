#!/usr/bin/env bash
# Proves desk's turnserver.conf against the REAL coturn of Debian trixie.
#
# What it plays, in throwaway containers on a private Docker network (never on
# the host's network, never with the host's secret):
#
#   1. the host's upgrade path: a turnserver.conf laid down BEFORE coturn is
#      installed (0600 root:root, as desk's hook used to leave it), then
#      `apt-get install coturn` with the options nivuus/installer uses
#      (--force-confdef --force-confold). The file must be kept byte for byte
#      and come out root:turnserver 0640 (coturn's postinst statoverride);
#   2. desk's own writer (hooks/installed_files.py), run inside the container
#      against its real /etc/group: root:turnserver 0640 again;
#   3. `turnserver -c /etc/turnserver.conf --pidfile=` run as the unit runs
#      it: as user `turnserver`. Its log must carry no configuration
#      complaint, and the listener and relay must be the addresses written;
#   4. an allocation with credentials minted exactly as
#      plateforme/src/signaling/ice.ts mints them (username
#      `<expiry>:<session>`, HMAC-SHA1 of the static secret, base64), relaying
#      to the allowed peer (the "controlled machine") and back;
#   5. the same credentials towards a peer the configuration denies (another
#      private address): no data may come back;
#   6. a wrong credential: refused;
#   7. a listening address absent from the machine (what a DHCP change of the
#      WAN address leaves behind): coturn must give up loudly, not serve.
#
# Needs Docker and network access for apt. Not run by CI (it needs both);
# run by hand: scripts/prove-native-coturn.sh. Exits non-zero on any failure.
# No secret is printed: the static secret is drawn per run and never echoed.
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=${COTURN_PROOF_IMAGE:-debian:trixie}
NET=desk-coturn-proof-$$
SUBNET=10.199.77.0/24
RELAY_IP=10.199.77.10
PEER_IP=10.199.77.20      # the controlled machine: the one allowed peer
OTHER_IP=10.199.77.30     # a private address the configuration denies
# Files reach the containers by `docker cp`, never by a bind mount: the
# daemon may not see this shell's filesystem (a sandboxed or per-session
# mount namespace shows it an empty directory instead).
WORK=$(mktemp -d)
failures=0

cleanup() {
    docker rm -f "$NET-relay" "$NET-peer" "$NET-other" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT
[ -n "${COTURN_PROOF_KEEP:-}" ] && trap - EXIT

pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; failures=$((failures + 1)); }
expect() {  # expect <label> <got> <want>
    if [ "$2" = "$3" ]; then pass "$1 ($2)"; else fail "$1: got '$2', want '$3'"; fi
}

docker network create --subnet "$SUBNET" "$NET" >/dev/null
start() {  # start <name> <ip>
    docker run -d --name "$NET-$1" --network "$NET" --ip "$2" "$IMAGE" sleep 3600 >/dev/null
    docker exec "$NET-$1" mkdir -p /work
}
start relay "$RELAY_IP"; start peer "$PEER_IP"; start other "$OTHER_IP"
in_relay() { docker exec "$NET-relay" sh -c "$1"; }

# --- The configuration desk writes, for this network --------------------------
# Drawn here, never printed. The writer needs a `turnserver` group on the root
# it writes to; a scratch root carries the caller's gid for this first copy.
SECRET=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
printf '%s' "$SECRET" > "$WORK/secret"
mkdir -p "$WORK/root/etc"
printf 'turnserver:x:%s:\n' "$(id -g)" > "$WORK/root/etc/group"
python3 - "$REPO/hooks" "$WORK/root/etc/turnserver.conf" "$RELAY_IP" "$PEER_IP" "$WORK/secret" <<'EOF'
import pathlib, sys
sys.path.insert(0, sys.argv[1])
from installed_files import write_turnserver_conf
secret = pathlib.Path(sys.argv[5]).read_text()
write_turnserver_conf(pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[3], secret, sys.argv[4])
EOF
cp "$WORK/root/etc/turnserver.conf" "$WORK/desk.conf"
docker cp "$REPO/hooks" "$NET-relay:/desk-hooks"
docker cp "$WORK/desk.conf" "$NET-relay:/work/desk.conf"
docker cp "$WORK/secret" "$NET-relay:/work/secret"
fetch() { docker cp "$NET-relay:/work/$1" "$WORK/$1" >/dev/null 2>&1 || : >"$WORK/$1"; }

# --- 1. The host's path: file first, package second ---------------------------
in_relay 'install -m 0600 -o root -g root /work/desk.conf /etc/turnserver.conf'
in_relay 'apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
    coturn python3-minimal >/work/apt.log 2>&1 </dev/null' \
    || { fetch apt.log; tail -5 "$WORK/apt.log"; fail "apt-get install coturn"; exit 1; }
expect "coturn version" "$(in_relay "dpkg-query -W -f '\${Version}' coturn")" "4.6.1-2"
expect "1. conf kept byte for byte by --force-confold" \
    "$(in_relay 'cmp -s /etc/turnserver.conf /work/desk.conf && echo same')" "same"
expect "1. owner and mode after coturn's postinst" \
    "$(in_relay 'stat -c "%U:%G %a" /etc/turnserver.conf')" "root:turnserver 640"

# --- 2. desk's writer on the real Debian root ---------------------------------
in_relay 'install -m 0600 -o root -g root /work/desk.conf /etc/turnserver.conf'
in_relay "python3 - <<'EOF'
import pathlib, sys
sys.path.insert(0, '/desk-hooks')
from installed_files import write_turnserver_conf
secret = pathlib.Path('/work/secret').read_text()
write_turnserver_conf(pathlib.Path('/etc/turnserver.conf'), '$RELAY_IP', '$RELAY_IP', secret, '$PEER_IP')
EOF"
expect "2. owner and mode after desk's writer" \
    "$(in_relay 'stat -c "%U:%G %a" /etc/turnserver.conf')" "root:turnserver 640"
expect "2. same content as the scratch-root copy" \
    "$(in_relay 'cmp -s /etc/turnserver.conf /work/desk.conf && echo same')" "same"

# --- 3. The daemon, as the unit runs it ---------------------------------------
# coturn.service: User=turnserver, ExecStart=/usr/bin/turnserver -c
# /etc/turnserver.conf --pidfile= (read in the installed unit).
in_relay 'setpriv --reuid=turnserver --regid=turnserver --init-groups \
    /usr/bin/turnserver -c /etc/turnserver.conf --pidfile= >/work/turnserver.log 2>&1 &'
for _ in $(seq 1 50); do
    fetch turnserver.log
    grep -q 'Total General servers' "$WORK/turnserver.log" 2>/dev/null && break
    sleep 0.2
done
log="$WORK/turnserver.log"
expect "3. the daemon is running as turnserver" \
    "$(in_relay 'for p in /proc/[0-9]*; do [ "$(cat $p/comm 2>/dev/null)" = turnserver ] && stat -c %U $p; done | sort -u')" "turnserver"
if grep -E -i 'wrong|bad configuration|unknown option|cannot open|cannot find config|permission denied|error' "$log" \
        | grep -v -i 'no error' >"$WORK/complaints"; then
    fail "3. configuration complaints in the log:"; sed 's/^/      /' "$WORK/complaints"
else
    pass "3. no configuration complaint in the log"
fi
grep -q "Listener address to use: $RELAY_IP" "$log" \
    && pass "3. listener on $RELAY_IP" || fail "3. listener on $RELAY_IP not in the log"
grep -q "Relay address to use: $RELAY_IP" "$log" \
    && pass "3. relay on $RELAY_IP" || fail "3. relay address not in the log"
grep -q -F -- "$SECRET" "$log" \
    && fail "3. the secret appears in the daemon's log" \
    || pass "3. the secret is not in the daemon's log"

# --- 4-6. Allocations ---------------------------------------------------------
docker exec "$NET-peer" sh -c 'apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive \
    apt-get install -y -qq coturn >/dev/null 2>&1 </dev/null'
docker exec -d "$NET-peer" turnutils_peer -L "$PEER_IP" -p 3480
docker exec -d "$NET-peer" turnutils_peer -L "$PEER_IP" -p 3481
docker exec "$NET-other" sh -c 'apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive \
    apt-get install -y -qq coturn >/dev/null 2>&1 </dev/null'
docker exec -d "$NET-other" turnutils_peer -L "$OTHER_IP" -p 3480
sleep 1

# Credentials as plateforme/src/signaling/ice.ts::deriverIdentifiants mints them.
read -r USERNAME CREDENTIAL < <(python3 - "$WORK/secret" <<'EOF'
import base64, hashlib, hmac, pathlib, sys, time
secret = pathlib.Path(sys.argv[1]).read_text()
username = f"{int(time.time()) + 3600}:proof-session"
print(username, base64.b64encode(hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()).decode())
EOF
)
# The client runs in the "other" container: any address may hold credentials.
uclient() {  # uclient <peer> <user> <password>
    docker exec "$NET-other" timeout 20 turnutils_uclient -c -n 10 -m 1 -e "$1" -r 3480 \
        -u "$2" -w "$3" "$RELAY_IP" 2>&1 || true
}
# A client refused before its first send prints no totals: that is zero.
received() { local n; n=$(sed -n 's/.*tot_recv_msgs=\([0-9]*\).*/\1/p' | tail -1); echo "${n:-0}"; }
# At its default verbosity coturn logs refusals, not successful allocations:
# the server-side evidence is its count of authentication refusals, read
# around each run, and the client-side evidence is what came back.
auth_refusals() { fetch turnserver.log; grep -c 'Cannot find credentials of user' "$log" || true; }

before=$(auth_refusals)
out=$(uclient "$PEER_IP" "$USERNAME" "$CREDENTIAL")
printf '%s\n' "$out" > "$WORK/uclient-allowed.log"
expect "4. 10 messages relayed to the allowed peer and back (allocation, permission, data)" \
    "$(received <<<"$out")" "10"
expect "4. no authentication refusal for ice.ts credentials" "$(auth_refusals)" "$before"

out=$(uclient "$OTHER_IP" "$USERNAME" "$CREDENTIAL")
expect "5. nothing relayed to a denied private peer" "$(received <<<"$out")" "0"
grep -q -i '403\|forbidden' <<<"$out" \
    && pass "5. the client is answered 403 Forbidden" || fail "5. no 403 for the denied peer"
fetch turnserver.log
grep -q "A peer IP $OTHER_IP denied" "$log" \
    && pass "5. the server logs the denied peer and its range" \
    || fail "5. the server did not log the denied peer"

before=$(auth_refusals)
out=$(uclient "$PEER_IP" "$USERNAME" "not-the-credential")
expect "6. a wrong credential relays nothing" "$(received <<<"$out")" "0"
[ "$(auth_refusals)" -gt "$before" ] \
    && pass "6. the server refuses the wrong credential" \
    || fail "6. no authentication refusal logged for a wrong credential"

# --- 7. A listening address the machine no longer has -------------------------
in_relay 'sed -e "s/^listening-ip=.*/listening-ip=203.0.113.77/" -e "s/^relay-ip=.*/relay-ip=203.0.113.77/" \
    -e "s/^listening-port=.*/listening-port=3479/" /etc/turnserver.conf > /work/stale.conf'
in_relay 'chgrp turnserver /work/stale.conf && chmod 640 /work/stale.conf'
in_relay 'timeout 120 setpriv --reuid=turnserver --regid=turnserver --init-groups \
    /usr/bin/turnserver -c /work/stale.conf --pidfile= >/work/stale.log 2>&1; echo "exit=$?" >>/work/stale.log' || true
fetch stale.log
# coturn retries the bind for about a minute, serving nothing, then gives up
# with "Fatal final failure" and exit status 255 (timeout would say 124).
expect "7. coturn on a vanished address finally exits 255, having served nothing" \
    "$(sed -n 's/^exit=//p' "$WORK/stale.log")" "255"
grep -q 'Fatal final failure: cannot bind .*203\.0\.113\.77' "$WORK/stale.log" \
    && pass "7. it names the address it could not bind" \
    || fail "7. no final bind failure logged"

echo
if [ "$failures" -ne 0 ]; then
    echo "FAILED: $failures check(s)"; exit 1
fi
echo "OK - desk's turnserver.conf runs on Debian trixie's coturn 4.6.1"
