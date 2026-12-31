import asyncio
from typing import Any
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from sqlalchemy.exc import IntegrityError

from database import session_factory
from db_models.enclose_moose_level_model import EncloseMooseLevel_DB
from api_schemas.enclose_moose_level_schema import EncloseMooseLevelCreate
from services.enclose_moose_service import level_create

STOCKHOLM = ZoneInfo("Europe/Stockholm")

API_URL = "https://api.enclose.horse/api/daily/{}"

BUFFER_SIZE = (
    0  # How many days behind we are from enclose.horse (can be 0 because we can access tommorow's enclose.horse level)
)
DAY_INDEX_OFFSET = (
    238 - BUFFER_SIZE  # The offset between our day_index and the one on enclose.horse
)
FETCH_HOUR = 12  # At what hour of the day this runs (doesn't really matter!)

# Maximum cumulative delay becomes BASE_DELAY * (2^MAX_TRIES - 1)
BASE_DELAY = 60  # Base delay in exponential backoff for fetch
MAX_TRIES = 10  # Max tries before moving to the next day


async def backfill_buffer():  # Will create BUFFER_SIZE levels from tommorow and forward
    today = datetime.now(STOCKHOLM).date()

    existing_moose_days = await asyncio.to_thread(get_existing_dates)
    missing_moose_days = [
        today + timedelta(days=i)
        for i in range(1, BUFFER_SIZE + 1)
        if today + timedelta(days=i) not in existing_moose_days
    ]

    failed: list[date] = []
    for day in missing_moose_days:
        if not await fetch_with_retry(day):
            failed.append(day)

    return failed


def get_existing_dates():
    with session_factory() as db:
        return {level.release_date for level in db.query(EncloseMooseLevel_DB.release_date).all()}


async def fetch_with_retry(moose_day: date):
    for attempt in range(MAX_TRIES + 1):
        try:
            horse_day = moose_day - timedelta(
                days=BUFFER_SIZE
            )  # We use levels from enclose.horse from BUFFER_SIZE days ago
            data = await asyncio.to_thread(fetch_level, horse_day)
            await asyncio.to_thread(create_level, moose_day, data)
            return True

        except Exception:
            if attempt == MAX_TRIES:
                return False

            await asyncio.sleep(BASE_DELAY * (2**attempt))

    return False  # Should never happen


def fetch_level(day: date):  # Feels pretty fragile, could stop working in the future!
    response = requests.get(
        API_URL.format(day.isoformat()),
        headers={
            "Origin": "https://enclose.horse",
            "Referer": f"https://enclose.horse/play/{day.isoformat()}",
            "Accept": "application/json",
        },
        timeout=30,
    )

    response.raise_for_status()
    return response.json()


def create_level(day: date, data: dict[str, Any]):
    with session_factory() as db:
        existing = db.query(EncloseMooseLevel_DB).filter(EncloseMooseLevel_DB.release_date == day).first()

        if existing:  # It is okay to have two levels on the same day but the auto-creater shouldn't create them
            return False

        create = EncloseMooseLevelCreate(
            release_date=day,
            day_index=data["dayNumber"] - DAY_INDEX_OFFSET,
            name_sv=data["name"],
            name_en=data["name"],
            encoded_grid=data["map"],
            wall_budget=data["budget"],
        )
        level = level_create(create)
        db.add(level)

        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return False

        return True


def get_next_fetch_time():  # At FETCH_HOUR, either later today or tommorow
    now = datetime.now(STOCKHOLM)
    target = now.replace(
        hour=FETCH_HOUR,
        minute=0,
        second=0,
        microsecond=0,
    )

    if now >= target:
        target += timedelta(days=1)

    return target


async def run_auto_fetch():
    failed_dates = await backfill_buffer()

    while True:
        # Wait until next fetch time
        target = get_next_fetch_time()
        now = datetime.now(STOCKHOLM)
        await asyncio.sleep((target - now).total_seconds())

        # Fetch the target day's level
        target_moose_day = datetime.now(STOCKHOLM).date() + timedelta(days=BUFFER_SIZE + 1)
        if not await fetch_with_retry(target_moose_day):
            failed_dates.append(target_moose_day)

        # Retry previously failed dates
        remaining: list[date] = []
        for day in set(failed_dates):
            if day == target_moose_day:
                remaining.append(day)
                continue

            if not await fetch_with_retry(day):
                remaining.append(day)

        failed_dates = remaining


"""
Here is some stuff I learned about enclose.horse (because I don't know where else to put it)

In the console, you can use:
    - __LEVEL__ for the info on a published level.
    - history.state when editing a level (you might need to place a wall and remove it for it to work).

You can also stop the debugger in an appropriate place (for example before x.loadFromMap is called). Doing this you can both import and export an encoded grid by
    import: x.loadFromMap(encoded_grid, budget)
    export: x.exportMap()
and also set the walls by
    x.setWallIndices(walls, true)
and probably other useful stuff!
"""

""" I leave here a different auto-fetcher that scrapes instead
import time
import requests
import datetime
from selenium import webdriver

# Grab this token by making a request manually and then copying this from the headers (in the network tab of DevTools)
auth_token = "bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMDIiLCJhdWQiOlsiZmFzdGFwaS11c2VyczphdXRoIl0sImV4cCI6MTc5NzQ1MTkyOH0.QR7nsCSzh6d1rOTGpcoV5TZIoo7uiwXdY-K0oN1kLPE"

# Start values.
horse_date = datetime.date(2026, 12, 5)
moose_date = datetime.date(2027, 1, 7)
day_index = 136

driver = webdriver.Chrome()
headers = {
    "Authorization": auth_token
}
for i in range(30):
    driver.get(f"https://enclose.horse/play/{horse_date}")
    time.sleep(1)
    name = driver.execute_script("return window.__LEVEL__.name")
    map = driver.execute_script("return window.__LEVEL__.map")
    budget = driver.execute_script("return window.__LEVEL__.budget")

    body = {
        "release_date": f"{moose_date}",
        "day_index": day_index,
        "name_en": name,
        "name_sv": name,
        "encoded_grid": map,
        "wall_budget": budget
    }

    result = requests.post("https://backend.fsektionen.se/enclose-moose/admin/levels", json=body, headers=headers)
    if (result.status_code != 200):
        print(result)
        print(result.content)
        break

    print(f"Created level {name}!")

    horse_date = horse_date + datetime.timedelta(1)
    moose_date = moose_date + datetime.timedelta(1)
    day_index += 1
"""
