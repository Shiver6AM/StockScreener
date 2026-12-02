#!/usr/bin/env bash
# Deploy `main` automatically when it changes, once its GitHub checks have passed.
#
# Run every few minutes by the stockscreener-update systemd timer (set it up with
# install-auto-update.sh). Safe to run by hand too: `bash infra/oracle/auto-update.sh`.
#
# - Does nothing if `main` hasn't changed (one cheap `git fetch`).
# - Waits while the GitHub checks for the new commit are still running.
# - Skips a commit whose checks failed (and says so on Discord once).
# - Runs deploy.sh, waits for the API to report healthy, then posts the result to the
#   admin Discord webhook (DISCORD_ADMIN_WEBHOOK_URL in .env), if one is set.
# - A commit whose deploy failed isn't retried; the next commit is.
set -euo pipefail

# Everything lives in main(), which bash reads in full before running. deploy.sh pulls
# new code, which may rewrite this file while it runs.
main() {
  local repo_dir state_dir branch=main
  repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  cd "$repo_dir"
  state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/stockscreener"
  mkdir -p "$state_dir"

  # Shared with deploy.sh, so a manual deploy and an automatic one never overlap.
  exec 9>"$state_dir/deploy.lock"
  if ! flock -n 9; then
    echo "A deploy is already running; trying again next time."
    return 0
  fi
  export STOCKSCREENER_DEPLOY_LOCK_HELD=1

  if [[ ! -f .env ]]; then
    echo "Missing .env; nothing to deploy." >&2
    return 1
  fi
  if [[ "$(git rev-parse --abbrev-ref HEAD)" != "$branch" ]]; then
    echo "The server checkout is not on '$branch'; automatic updates are paused."
    return 0
  fi

  git fetch --quiet origin "$branch"
  local local_sha remote_sha short subject
  local_sha="$(git rev-parse HEAD)"
  remote_sha="$(git rev-parse FETCH_HEAD)"
  if [[ "$local_sha" == "$remote_sha" ]]; then
    return 0  # up to date
  fi
  short="${remote_sha:0:7}"
  subject="$(git log -1 --format=%s "$remote_sha")"

  if [[ -f "$state_dir/skip_sha" && "$(cat "$state_dir/skip_sha")" == "$remote_sha" ]]; then
    return 0  # already reported as failed; wait for a newer commit
  fi
  if ! git merge-base --is-ancestor "$local_sha" "$remote_sha"; then
    skip "$remote_sha" "⚠️ StockScreener auto-update: the server's copy has changes that aren't on GitHub, so $short can't be applied. Run \`git status\` in ~/stockscreener."
    return 0
  fi

  local checks
  checks="$(ci_status "$remote_sha")"
  case "$checks" in
    success) ;;
    pending)
      echo "Checks for $short are still running; trying again next time."
      return 0 ;;
    failure)
      skip "$remote_sha" "❌ StockScreener auto-update: GitHub checks failed for $short ($subject). Not deploying it."
      return 0 ;;
    *)
      echo "Couldn't read the GitHub checks for $short ($checks); trying again next time."
      return 0 ;;
  esac

  echo "Deploying $short: $subject"
  local log_file="$state_dir/last-deploy.log"
  if bash infra/oracle/deploy.sh >"$log_file" 2>&1 && wait_healthy; then
    rm -f "$state_dir/skip_sha"
    notify "✅ StockScreener updated to $short: $subject"
  else
    skip "$remote_sha" "❌ StockScreener auto-update: deploying $short failed ($subject). Last lines of the log:
\`\`\`
$(tail -n 15 "$log_file" | cut -c1-180)
\`\`\`
Full log on the server: $log_file"
  fi
}

# Print success | pending | failure | error:<reason> for the commit's GitHub check runs.
ci_status() {
  local origin
  origin="$(git remote get-url origin)"
  python3 - "$origin" "$1" <<'PY'
import json, re, sys, urllib.request

origin, sha = sys.argv[1], sys.argv[2]
m = re.search(r"github\.com[:/]([^/]+)/(.+?)(?:\.git)?/?$", origin)
if not m:
    print("error:origin is not a GitHub repository")
    sys.exit()
url = f"https://api.github.com/repos/{m[1]}/{m[2]}/commits/{sha}/check-runs?per_page=100"
req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                           "User-Agent": "stockscreener-auto-update"})
try:
    with urllib.request.urlopen(req, timeout=20) as resp:
        runs = json.load(resp)["check_runs"]
except Exception as exc:  # network, rate limit, ...
    print(f"error:{exc}")
    sys.exit()
if not runs:
    print("pending")  # CI hasn't started yet
elif any(r["status"] != "completed" for r in runs):
    print("pending")
elif all(r["conclusion"] in ("success", "skipped", "neutral") for r in runs):
    print("success")
else:
    print("failure")
PY
}

# Wait up to 5 minutes for the API container to report healthy.
wait_healthy() {
  local i state
  for i in $(seq 1 30); do
    state="$(docker compose -f infra/docker-compose.yml --env-file .env ps api --format '{{.Health}}' 2>/dev/null || true)"
    [[ "$state" == "healthy" ]] && return 0
    sleep 10
  done
  echo "The API did not become healthy within 5 minutes (last state: ${state:-unknown})." >>"$state_dir/last-deploy.log"
  return 1
}

# Remember a commit we won't retry, and report it once.
skip() {
  echo "$1" >"$state_dir/skip_sha"
  notify "$2"
}

notify() {
  echo "$1"
  local url
  url="$(grep -E '^DISCORD_ADMIN_WEBHOOK_URL=' .env | tail -n 1 | cut -d= -f2- | tr -d '"'"'"' \r')"
  [[ -n "$url" ]] || return 0
  python3 -c 'import json, sys; print(json.dumps({"content": sys.argv[1][:1900]}))' "$1" \
    | curl -fsS -m 15 -H "Content-Type: application/json" -d @- "$url" >/dev/null \
    || echo "(Couldn't post to Discord.)"
}

main "$@"
exit $?
