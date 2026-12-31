import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./clinic.db")
HOLD_MINUTES = int(os.environ.get("HOLD_MINUTES", "5"))
SLOT_MINUTES = 15  # every doctor's calendar is cut into 15-minute slots
