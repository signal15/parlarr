#!/usr/bin/env bash
# Smoke test of a built Parlarr image (docs/design/04-testing.md section 13).
#
#   scripts/docker_smoke.sh <image>
#
# Runs the container with a unique name, a random local port, PUID/PGID 1234 and a fresh
# /config volume, then checks: /ping and the healthcheck, the web interface, the CLI, ffmpeg
# with libass (spec lesson 8), tesseract, faster-whisper, /api/v1/system/status, a non-root
# app process and the ownership of /config. The container and volume are always removed.
set -euo pipefail

image="${1:?usage: scripts/docker_smoke.sh <image>}"
id="parlarr-smoke-${GITHUB_RUN_ID:-local}-$$-${RANDOM}"
uid=1234

cleanup() {
    docker rm -f "$id" >/dev/null 2>&1 || true
    docker volume rm "$id-config" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    docker logs --tail 50 "$id" >&2 || true
    exit 1
}

pass() { echo "ok: $*"; }

in_container() { docker exec "$id" "$@"; }

# grep that reads all of its input: with pipefail, `grep -q` stopping early would make the
# writer fail with SIGPIPE.
has() { grep "$@" >/dev/null; }

docker volume create "$id-config" >/dev/null
docker run -d --name "$id" -p 127.0.0.1::9797 -e PUID=$uid -e PGID=$uid \
    -v "$id-config:/config" "$image" >/dev/null
port="$(docker port "$id" 9797/tcp | head -n 1 | sed 's/.*://')"
url="http://127.0.0.1:$port"

for _ in $(seq 60); do
    curl -fsS -o /dev/null "$url/ping" 2>/dev/null && break
    sleep 1
done
curl -fsS "$url/ping" | has '"OK"' || fail "/ping did not answer within 60 s"
pass "/ping"

health=""
for _ in $(seq 60); do
    health="$(docker inspect -f '{{.State.Health.Status}}' "$id")"
    [ "$health" = healthy ] && break
    sleep 1
done
[ "$health" = healthy ] || fail "health status is '$health', expected healthy"
pass "healthcheck: healthy"

curl -fsSL "$url/" | has '<div id="root">' || fail "the web interface is not served"
pass "web interface on 9797"

in_container parlarr --version | has '^Parlarr ' || fail "parlarr --version"
pass "$(in_container parlarr --version)"

in_container ffmpeg -hide_banner -filters | has -E '^ *[.A-Z|]+ +subtitles ' \
    || fail "ffmpeg has no subtitles filter (libass)"
pass "ffmpeg has libass (subtitles filter)"

in_container tesseract --version >/dev/null 2>&1 || fail "tesseract --version"
pass "tesseract"

in_container python -c "import faster_whisper" || fail "import faster_whisper"
pass "faster-whisper importable"

# shellcheck disable=SC2016 # the awk program is meant to reach awk unexpanded
process_uid="$(in_container awk '/^Uid:/ {print $2}' /proc/1/status)"
[ "$process_uid" = "$uid" ] || fail "the app runs as uid $process_uid, expected $uid"
pass "app process runs as uid $uid (not root)"

# -ignore_readdir_race: SQLite journal files may vanish while find walks the directory.
foreign="$(in_container find /config -ignore_readdir_race \( ! -user $uid -o ! -group $uid \) -print)" \
    || fail "could not list /config"
[ -z "$foreign" ] || fail "files in /config not owned by $uid:$uid: $foreign"
[ -n "$(in_container find /config -ignore_readdir_race -name parlarr.db)" ] || fail "no database in /config"
pass "/config owned by $uid:$uid"

# The API answers only after the first-run setup has created the login (as the wizard does).
curl -fsS -o /dev/null -X POST -H "Origin: $url" -H "Content-Type: application/json" \
    -d '{"username": "smoke", "password": "smoke-test-password"}' \
    "$url/api/v1/setup/credentials" || fail "setup: creating the login failed"
pass "setup wizard: login created"

key="$(docker exec -u "$uid:$uid" "$id" parlarr apikey)"
status="$(curl -fsS -H "X-Api-Key: $key" "$url/api/v1/system/status")" \
    || fail "/api/v1/system/status"
echo "$status" | has '"hasLibass":true' || fail "system status: hasLibass is not true"
echo "$status" | has -E '"tesseract":\{"available":true' \
    || fail "system status: tesseract is not available"
echo "$status" | has '"localWhisperAvailable":true' \
    || fail "system status: local whisper is not available"
pass "/api/v1/system/status: hasLibass, tesseract and local whisper available"

echo "docker smoke test passed: $image"
