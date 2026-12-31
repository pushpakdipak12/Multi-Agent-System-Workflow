"""Run the background jobs once (for cron) or forever.

    python -m scripts.run_scheduler --once          # run every job once
    python -m scripts.run_scheduler                 # loop every SCHEDULER_SECONDS
"""
import argparse
import json
import logging
import time

from app import db
from app.scheduler import run_once


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--seconds", type=int, default=60)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    db.init()
    while True:
        print(json.dumps(run_once(), default=str))
        if args.once:
            return
        time.sleep(args.seconds)


if __name__ == "__main__":
    main()
