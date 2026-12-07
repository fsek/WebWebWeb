"""
Runs the Teknologappen post sync in the background.

Every gunicorn worker runs `sync_loop`, but state lives in Redis so only one sync
runs at a time across workers:
- a lock key, held while a sync runs
- `requested_at`, set (via `request_sync`) after post holders or stil-ids change.
  A sync runs once no new request has come in for DEBOUNCE_SECONDS
- `last_run_at`, so a full sync also runs every TEKNOLOGAPPEN_SYNC_INTERVAL_MINUTES,
  catching up on failed runs and changes made in Teknologappen

Env:
- TEKNOLOGAPPEN_SYNC: `off` (default), `dry-run` (only logs planned changes) or `on`
- TEKNOLOGAPPEN_API_KEY
- TEKNOLOGAPPEN_ROOT_PATH: the guild's group in Teknologappen, e.g. `tlth.f`
- TEKNOLOGAPPEN_SYNC_INTERVAL_MINUTES: default 60, 0 disables the timer
"""

import asyncio
import logging
import os
import sys
import time
import uuid
from typing import Literal

import redis.asyncio as aioredis

import database
from database import session_factory
from services.teknologappen.client import TeknologappenClient
from services.teknologappen.sync import SyncMode, SyncSummary, TeknologappenSync

logger = logging.getLogger("teknologappen")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(asctime)s teknologappen %(levelname)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

LOCK_KEY = "teknologappen:sync:lock"
REQUESTED_KEY = "teknologappen:sync:requested_at"
LAST_RUN_KEY = "teknologappen:sync:last_run_at"

# A sync that takes longer than this is assumed dead and its lock is released
LOCK_TTL_SECONDS = 15 * 60
# Gives several quick edits time to land before syncing them
DEBOUNCE_SECONDS = 30
POLL_SECONDS = 10


def get_mode() -> Literal["off", "dry-run", "on"]:
    mode = os.getenv("TEKNOLOGAPPEN_SYNC", "off").lower()
    if mode in ("dry-run", "on"):
        return mode
    return "off"


def get_interval_seconds() -> int:
    try:
        return int(os.getenv("TEKNOLOGAPPEN_SYNC_INTERVAL_MINUTES", "60")) * 60
    except ValueError:
        return 60 * 60


def config_error() -> str | None:
    if not os.getenv("TEKNOLOGAPPEN_API_KEY"):
        return "TEKNOLOGAPPEN_API_KEY is not set"
    if not os.getenv("TEKNOLOGAPPEN_ROOT_PATH"):
        return "TEKNOLOGAPPEN_ROOT_PATH is not set"
    return None


def run_sync(mode: SyncMode) -> SyncSummary:
    """Runs one sync. Blocking, call it from a thread"""
    client = TeknologappenClient(os.environ["TEKNOLOGAPPEN_API_KEY"])
    try:
        with session_factory() as db:
            return TeknologappenSync(db, client, os.environ["TEKNOLOGAPPEN_ROOT_PATH"], mode).run()
    finally:
        client.close()


async def try_run_locked(redis: aioredis.Redis, mode: SyncMode) -> SyncSummary | None:
    """Runs a sync unless one is already running somewhere. Returns None if it was"""
    token = str(uuid.uuid4())
    if not await redis.set(LOCK_KEY, token, nx=True, ex=LOCK_TTL_SECONDS):
        return None

    try:
        # Cleared before reading the database, so a change landing during the run requests another one
        await redis.delete(REQUESTED_KEY)
        await redis.set(LAST_RUN_KEY, str(time.time()))
        return await asyncio.to_thread(run_sync, mode)
    finally:
        if await redis.get(LOCK_KEY) == token:
            await redis.delete(LOCK_KEY)


async def request_sync():
    """Asks for a sync soon. Use as a FastAPI background task after post holders or stil-ids change"""
    if get_mode() == "off" or database.redis_client is None:
        return
    try:
        await database.redis_client.set(REQUESTED_KEY, str(time.time()))
    except Exception as e:
        logger.warning(f"Could not request a sync: {e}")


async def _is_due(redis: aioredis.Redis) -> bool:
    now = time.time()

    requested_at = await redis.get(REQUESTED_KEY)
    if requested_at is not None and now - float(requested_at) >= DEBOUNCE_SECONDS:
        return True

    interval = get_interval_seconds()
    if interval > 0:
        last_run_at = await redis.get(LAST_RUN_KEY)
        if last_run_at is None or now - float(last_run_at) >= interval:
            return True

    return False


async def sync_loop():
    """Started from the app lifespan in every worker"""
    mode = get_mode()
    if mode == "off":
        return
    error = config_error()
    if error:
        logger.error(f"Teknologappen sync is {mode} but {error}, not starting it")
        return

    logger.info(f"Teknologappen sync started in mode {mode}")
    while True:
        await asyncio.sleep(POLL_SECONDS)
        redis = database.redis_client
        if redis is None:
            continue
        try:
            if await _is_due(redis):
                await try_run_locked(redis, mode)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Teknologappen sync failed: {e}")
