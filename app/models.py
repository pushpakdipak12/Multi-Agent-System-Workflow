"""Database schema. Works on Postgres and SQLite.

Every row that belongs to a clinic carries clinic_id, so one database can
serve many clinics and every query can be filtered to one of them.
"""
from datetime import date, datetime, time

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer,
    String, Text, Time, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SLOT_STATUSES = ("free", "held", "booked", "blocked")
BOOKING_STATUSES = ("held", "confirmed", "cancelled", "completed", "no_show", "expired")
ACTIVE_BOOKING_STATUSES = ("held", "confirmed")


class Base(DeclarativeBase):
    pass


class Clinic(Base):
    __tablename__ = "clinics"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # slug, e.g. "hasya-dental"
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(40))  # dental, skin, ...
    city: Mapped[str] = mapped_column(String(60))
    address: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(20))
    timezone: Mapped[str] = mapped_column(String(40), default="Asia/Kolkata")
    languages: Mapped[str] = mapped_column(String(80), default="en,hi,mr")
    cancel_notice_hours: Mapped[int] = mapped_column(Integer, default=4)
    min_lead_minutes: Mapped[int] = mapped_column(Integer, default=30)  # earliest bookable start from now
    booking_window_days: Mapped[int] = mapped_column(Integer, default=28)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)

    doctors: Mapped[list["Doctor"]] = relationship(back_populates="clinic")
    services: Mapped[list["Service"]] = relationship(back_populates="clinic")


class Doctor(Base):
    __tablename__ = "doctors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(40))  # dentist, orthodontist, hygienist, dermatologist, cosmetologist
    qualification: Mapped[str] = mapped_column(String(120), default="")
    languages: Mapped[str] = mapped_column(String(80), default="en,hi,mr")
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    clinic: Mapped[Clinic] = relationship(back_populates="doctors")
    services: Mapped[list["Service"]] = relationship(secondary="doctor_services", back_populates="doctors")


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (
        UniqueConstraint("clinic_id", "code"),
        CheckConstraint("duration_min > 0 AND duration_min % 15 = 0", name="ck_service_duration"),
        CheckConstraint("price_inr >= 0", name="ck_service_price"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(60), default="")
    duration_min: Mapped[int] = mapped_column(Integer)
    price_inr: Mapped[int] = mapped_column(Integer)
    price_note: Mapped[str] = mapped_column(String(160), default="")  # e.g. "per session", "starts from"
    description: Mapped[str] = mapped_column(Text, default="")
    bookable_in_chat: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    clinic: Mapped[Clinic] = relationship(back_populates="services")
    doctors: Mapped[list[Doctor]] = relationship(secondary="doctor_services", back_populates="services")


class DoctorService(Base):
    __tablename__ = "doctor_services"
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"), primary_key=True)


class WorkingHours(Base):
    """One shift of one doctor on one weekday. Two rows on a day = split shift."""
    __tablename__ = "working_hours"
    __table_args__ = (CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_wh_weekday"),
                      CheckConstraint("end_time > start_time", name="ck_wh_order"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    weekday: Mapped[int] = mapped_column(Integer)  # 0 = Monday ... 6 = Sunday
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)


class Break(Base):
    """A recurring break inside a shift, such as lunch or tea."""
    __tablename__ = "breaks"
    __table_args__ = (CheckConstraint("end_time > start_time", name="ck_break_order"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = every day
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)
    label: Mapped[str] = mapped_column(String(40), default="break")


class Holiday(Base):
    """A clinic holiday (doctor_id empty) or one doctor's leave day."""
    __tablename__ = "holidays"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"), nullable=True)
    day: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(120))


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (UniqueConstraint("clinic_id", "phone"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))  # E.164, e.g. +919000000001
    preferred_language: Mapped[str] = mapped_column(String(10), default="en")
    preferred_doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"), nullable=True)
    preferred_time: Mapped[str | None] = mapped_column(String(12), nullable=True)  # morning, afternoon, evening
    remember: Mapped[bool] = mapped_column(Boolean, default=True)  # False after "forget my preferences"
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("status IN ('held','confirmed','cancelled','completed','no_show','expired')",
                        name="ck_booking_status"),
        CheckConstraint("end_at > start_at", name="ck_booking_order"),
        Index("ix_bookings_clinic_start", "clinic_id", "start_at"),
        Index("ix_bookings_patient", "patient_id", "status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"))
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"))
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20))
    hold_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    price_inr: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20), default="chat")  # chat (the booking assistant), phone, walk_in
    created_at: Mapped[datetime] = mapped_column(DateTime)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    reschedule_count: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")

    patient: Mapped[Patient] = relationship()
    doctor: Mapped[Doctor] = relationship()
    service: Mapped[Service] = relationship()


class Slot(Base):
    """A 15-minute piece of one doctor's calendar.

    The double-booking guarantee lives here: a slot row has one booking_id,
    and it is only ever claimed by a conditional UPDATE that checks the slot
    is still free (see app/booking/service.py).
    """
    __tablename__ = "slots"
    __table_args__ = (
        UniqueConstraint("doctor_id", "start_at", name="uq_slot_doctor_start"),
        CheckConstraint("status IN ('free','held','booked','blocked')", name="ck_slot_status"),
        CheckConstraint(
            "(status IN ('held','booked') AND booking_id IS NOT NULL) OR "
            "(status IN ('free','blocked') AND booking_id IS NULL)",
            name="ck_slot_owner",
        ),
        CheckConstraint("status = 'held' OR hold_expires_at IS NULL", name="ck_slot_hold"),
        Index("ix_slots_clinic_day", "clinic_id", "start_at", "status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"))
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), default="free")
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"), nullable=True, index=True)
    hold_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    block_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # "calendar" when a busy event blocks it


class BookingEvent(Base):
    """History of every change to a booking, for the owner dashboard and audits."""
    __tablename__ = "booking_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    event: Mapped[str] = mapped_column(String(30))  # held, confirmed, cancelled, rescheduled, expired, completed, no_show
    actor: Mapped[str] = mapped_column(String(20), default="patient")  # patient, agent, owner, system
    detail: Mapped[str] = mapped_column(Text, default="")


class Handoff(Base):
    """A chat handed to clinic staff. The graph stays paused until staff reply."""
    __tablename__ = "handoffs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String(80), index=True)
    phone: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))  # medical, urgent, complaint, person, unclear
    reason: Mapped[str] = mapped_column(Text, default="")
    patient_message: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="open")  # open, answered
    created_at: Mapped[datetime] = mapped_column(DateTime)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    staff_reply: Mapped[str | None] = mapped_column(Text, nullable=True)


class Reminder(Base):
    """One reminder for one booking time, shown to staff on the owner dashboard's call list.
    The unique key stops a duplicate, and a reschedule (new start time) gets fresh rows while
    the old ones are skipped. status: pending (not given yet), sent (staff reminded the patient),
    skipped (booking changed, visit time passed, or staff skipped it). 'sending' and 'failed'
    are left from when reminders were sent as messages."""
    __tablename__ = "reminders"
    __table_args__ = (
        UniqueConstraint("booking_id", "kind", "for_start", name="uq_reminder_once"),
        CheckConstraint("status IN ('pending','sending','sent','skipped','failed')", name="ck_reminder_status"),
        Index("ix_reminders_due", "status", "due_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), index=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"))
    kind: Mapped[str] = mapped_column(String(8))      # 24h, 2h
    for_start: Mapped[datetime] = mapped_column(DateTime)  # the booking time this reminder is about
    due_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    channel: Mapped[str | None] = mapped_column(String(12), nullable=True)  # staff
    detail: Mapped[str] = mapped_column(Text, default="")


class ChatActivity(Base):
    """When a number last wrote in the web chat, for the dashboard's recent chats."""
    __tablename__ = "chat_activity"
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), primary_key=True)
    last_inbound_at: Mapped[datetime] = mapped_column(DateTime)


class CalendarEvent(Base):
    """The Google Calendar event that mirrors one booking (phase 8: calendar sync)."""
    __tablename__ = "calendar_events"
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), primary_key=True)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), index=True)
    calendar_id: Mapped[str] = mapped_column(String(255))
    event_id: Mapped[str] = mapped_column(String(64))
    synced: Mapped[str] = mapped_column(String(200), default="")  # what the event shows, to spot changes
    status: Mapped[str] = mapped_column(String(10), default="ok")  # ok, deleted, error
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class CalendarSync(Base):
    """Where each clinic's calendar sync stands, for the dashboard."""
    __tablename__ = "calendar_sync"
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), primary_key=True)
    calendar_id: Mapped[str] = mapped_column(String(255))
    last_pull_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    blocked_slots: Mapped[int] = mapped_column(Integer, default=0)
    conflicts: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of calendar events over bookings
    last_error: Mapped[str] = mapped_column(Text, default="")
