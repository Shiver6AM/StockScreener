"""Constants shared by the API and workers (kept free of heavy imports)."""

WORKER_HEARTBEAT_KEY = "stockscreener:worker:heartbeat"
IDLE_WARNING_SENT_KEY = "stockscreener:resources:idle-warning-sent"
BOOTSTRAP_LOCK_KEY = "stockscreener:bootstrap:lock"
BOOTSTRAP_LOCK_SECONDS = 8 * 3600  # longer than the slowest first load
