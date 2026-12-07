from fastapi import APIRouter, HTTPException
from api_schemas.room_booking_schemas import (
    RoomBookingCreate,
    RoomBookingRead,
    RoomBookingUpdate,
    RoomBookingsBetweenDates,
)
from database import DB_dependency
import datetime
from typing import Annotated
from user.permission import Permission
from db_models.user_model import User_DB
from db_models.room_booking_model import RoomBooking_DB
from helpers.types import ROOMS
from services.room_booking_service import create_new_room_booking
from mailer import cafe_mailer
from helpers.constants import MAX_RECURSION_TIME, MAX_RECURSION_STEPS
from datetime import timezone
from zoneinfo import ZoneInfo

room_router = APIRouter()


def _to_local(dt: datetime.datetime, tz: ZoneInfo) -> datetime.datetime:
    # Treat naive datetimes as local; convert aware datetimes to the provided local tz
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)


@room_router.post(
    "/", response_model=list[RoomBookingRead], dependencies=[Permission.require("manage", "RoomBookings")]
)
def create_room_booking(
    data: RoomBookingCreate,
    current_user: Annotated[User_DB, Permission.require("manage", "RoomBookings")],
    db: DB_dependency,
):
    room_booking = create_new_room_booking(data, current_user, db)

    booking_list: list["RoomBooking_DB"] = [room_booking]

    if not (data.recur_interval_days is None or data.recur_until is None or data.recur_interval_days == 0):
        if data.recur_interval_days < 1:
            raise HTTPException(400, "Invalid argument for recurring interval days")

        local_tz = ZoneInfo("Europe/Stockholm")

        # We start at index 1 since the first booking is already created
        index = 1
        first_start_local = _to_local(data.start_time, local_tz)
        first_end_local = _to_local(data.end_time, local_tz)
        # This will bug if the start and end time are in different DST offsets
        # but this will never happen :)
        duration = first_end_local - first_start_local

        recur_until_local = _to_local(data.recur_until, local_tz)

        while True:
            next_start_local = first_start_local + datetime.timedelta(days=data.recur_interval_days * index)
            if not (
                next_start_local <= recur_until_local
                and next_start_local < first_start_local + datetime.timedelta(days=MAX_RECURSION_TIME)
                and index < MAX_RECURSION_STEPS
            ):
                break

            next_end_local = next_start_local + duration

            booking_clone = data.model_copy(
                update={
                    # Convert back to UTC for storage so UTC changes over DST while local stays constant
                    "start_time": next_start_local.astimezone(timezone.utc),
                    "end_time": next_end_local.astimezone(timezone.utc),
                }
            )
            booking = create_new_room_booking(booking_clone, current_user, db)
            booking_list.append(booking)
            index += 1

    db.add_all(booking_list)
    db.flush()

    if room_booking.room == "Hilbert Cafe":
        cafe_mailer.cafe_mailer(room_booking, len(booking_list))

    db.commit()

    return booking_list


@room_router.get(
    "/get_booking/{booking_id}",
    response_model=RoomBookingRead,
    dependencies=[Permission.member()],
)
def get_room_booking(booking_id: int, db: DB_dependency):
    booking = db.query(RoomBooking_DB).filter(RoomBooking_DB.id == booking_id).one_or_none()
    if booking is None:
        raise HTTPException(404, detail="Room booking not found")
    return booking


@room_router.get(
    "/get_all",
    response_model=list[RoomBookingRead],
    dependencies=[Permission.member()],
)
def get_all_room_bookings(db: DB_dependency):
    bookings = db.query(RoomBooking_DB).all()
    return bookings


# Får göra en fuling här o göra routen till en post för att kunna skicka med en JSON body
@room_router.post(
    "/get_between_times",
    response_model=list[RoomBookingRead],
    dependencies=[Permission.member()],
)
def get_room_bookings_between_times(db: DB_dependency, data: RoomBookingsBetweenDates):
    bookings = (
        db.query(RoomBooking_DB)
        .filter((RoomBooking_DB.start_time >= data.start_time) & (RoomBooking_DB.end_time <= data.end_time))
        .all()
    )
    return bookings


@room_router.get(
    "/get_by_room/",
    response_model=list[RoomBookingRead],
    dependencies=[Permission.member()],
)
def get_bookings_by_room(room: ROOMS, db: DB_dependency):
    bookings = db.query(RoomBooking_DB).filter(RoomBooking_DB.room == room).all()
    return bookings


@room_router.delete(
    "/{booking_id}", response_model=RoomBookingRead, dependencies=[Permission.require("manage", "RoomBookings")]
)
def remove_room_booking(
    booking_id: int,
    db: DB_dependency,
):
    booking = db.query(RoomBooking_DB).filter(RoomBooking_DB.id == booking_id).one_or_none()
    if booking is None:
        raise HTTPException(404, "Room booking not found")

    db.delete(booking)
    db.commit()
    return booking


@room_router.patch(
    "/{booking_id}", response_model=RoomBookingRead, dependencies=[Permission.require("manage", "RoomBookings")]
)
def update_room_booking(
    booking_id: int,
    data: RoomBookingUpdate,
    db: DB_dependency,
):
    booking = db.query(RoomBooking_DB).filter(RoomBooking_DB.id == booking_id).one_or_none()
    if booking is None:
        raise HTTPException(404, "Room booking not found")

    # Fill in missing values with current booking values
    new_start = data.start_time if data.start_time is not None else booking.start_time
    new_end = data.end_time if data.end_time is not None else booking.end_time

    if new_end <= new_start:
        raise HTTPException(400, "End time must be after start time")

    overlapping_booking = (
        db.query(RoomBooking_DB)
        .filter(
            (RoomBooking_DB.id != booking.id)
            & (RoomBooking_DB.room == booking.room)
            & (RoomBooking_DB.start_time < new_end)
            & (new_start < RoomBooking_DB.end_time)
        )
        .first()
    )

    if overlapping_booking:
        raise HTTPException(400, "The booking clashes with another booking")

    time_changed = new_start != booking.start_time or new_end != booking.end_time

    for var, value in vars(data).items():
        setattr(booking, var, value) if value else None

    # A moved cafe booking needs to be re-approved by the cafe
    needs_reconfirm = booking.room == "Hilbert Cafe" and time_changed
    if needs_reconfirm:
        booking.confirmed = False

    db.commit()
    db.refresh(booking)

    if needs_reconfirm:
        cafe_mailer.cafe_mailer(booking)

    return booking


# For now this is hardcoded to cafe, so the permission is also hardcoded to cafe.
@room_router.patch(
    "/confirm/{booking_id}", response_model=RoomBookingRead, dependencies=[Permission.require("manage", "Cafe")]
)
def confirm_room_booking(
    booking_id: int,
    db: DB_dependency,
):
    booking = db.query(RoomBooking_DB).filter(RoomBooking_DB.id == booking_id).one_or_none()
    if booking is None:
        raise HTTPException(404, "Room booking not found")

    if booking.room != "Hilbert Cafe":
        raise HTTPException(400, "Only Hilbert Cafe bookings can be confirmed")

    booking.confirmed = True
    db.commit()
    db.refresh(booking)
    return booking
