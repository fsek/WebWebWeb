import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, status

from api_schemas.teknologappen_schema import TeknologappenSyncRead
from database import get_redis
from services.teknologappen.scheduler import config_error, get_mode, try_run_locked
from user.permission import Permission

teknologappen_router = APIRouter()


@teknologappen_router.post(
    "/sync",
    response_model=TeknologappenSyncRead,
    dependencies=[Permission.require("manage", "Teknologappen")],
)
async def sync_posts(dry_run: bool = True, redis: aioredis.Redis = Depends(get_redis)):
    """
    Syncs post holders to Teknologappen groups now. A dry run only reports what would change,
    and works even while the background sync is off. A real run requires TEKNOLOGAPPEN_SYNC=on.
    """
    error = config_error()
    if error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=error)
    if not dry_run and get_mode() != "on":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Teknologappen sync is not turned on")

    try:
        summary = await try_run_locked(redis, "dry-run" if dry_run else "on")
    except Exception as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Teknologappen sync failed: {e}")

    if summary is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="A sync is already running")
    return summary
