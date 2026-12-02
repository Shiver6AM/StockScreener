"""Test configuration. Settings are forced to the test environment before app imports."""

import os

os.environ["APP_ENV"] = "test"
os.environ.setdefault("DISCORD_ADMIN_WEBHOOK_URL", "")
if os.environ.get("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
if os.environ.get("TEST_REDIS_URL"):
    os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
