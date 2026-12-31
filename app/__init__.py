"""Clinic booking agent (web chat). Phase 1: booking core."""
from app.dotenv import load as _load_dotenv

# Settings from the project's .env, for uvicorn and every script (python -m scripts...).
# Anything already set in the terminal wins; tests switch this off.
_load_dotenv()
