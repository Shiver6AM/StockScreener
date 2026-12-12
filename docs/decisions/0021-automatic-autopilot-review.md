# 0021: Automatic Autopilot review

Status: accepted (2026-12-12)

## Context

The owner wants Autopilot's output analysed continuously, either by the app or by Claude
reading it automatically. The app already checks itself (ADR 0020). A second opinion from
Claude is useful for judgement calls the fixed checks miss, such as a bug or a search going
in circles. Uploading exports by hand is a chore, though. The server is private on Tailscale,
so a cloud session can't reach it, and the StockScreener repository is public.

## Decision

- The app pushes the results out; nothing reaches into the server. Twice a day, job
  `autopilot_review` builds a compact review file (`autopilot/review.py`): progress,
  digest, champion weights and version history, the last 8 challengers in full, the last
  4 optimizer runs' checks, and the log tail. It is about 75 KB instead of ~700 KB, so it is
  cheap to read every day. The job commits it to the owner's private repository through
  the GitHub contents API (`providers/github.py`), with a token limited to that repository.
- Unchanged content (apart from the timestamp) is not committed, so the git history is a
  list of real changes and the reviewer can diff against its last review.
- It refuses to publish to a public repository.
- A daily scheduled Claude session follows the reviewer instructions in
  `docs/AUTOPILOT.md`. It posts nothing when nothing changed, and otherwise one short
  comment on an issue in the private repository. It may open a pull request here for a
  clear bug, never merges it, and never puts review data in this public repository.
- Off unless `REVIEW_GITHUB_REPO` and `REVIEW_GITHUB_TOKEN` are set.

## Consequences

- One small file a day for Claude to read, and silence on quiet days, keeps the owner's plan
  usage low. The interval can be raised or lowered on the scheduled task without changing
  code.
- One more secret on the server (a narrowly scoped GitHub token).
