import logging
import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from psycopg import Error

from feed_service.queue import notify_generation
from .plans import enqueue, midnight
from .security import connect_db

logger = logging.getLogger(__name__)


def schedule_one() -> bool:
    with connect_db() as db:
        row = db.execute("""
            SELECT p.user_id, p.timezone, p.next_run_at, u.username
            FROM auth.preferences p JOIN auth.users u ON u.id = p.user_id
            WHERE p.next_run_at <= now() ORDER BY p.next_run_at, p.user_id
            LIMIT 1 FOR UPDATE OF p SKIP LOCKED
            """).fetchone()
        if row is None:
            return False
        end = row["next_run_at"]
        zone = ZoneInfo(row["timezone"])
        today = end.astimezone(zone).date()
        day = today - timedelta(days=1)
        start = midnight(day, zone)
        plan = db.execute("""
            SELECT plan FROM auth.plans WHERE user_id = %s AND effective_at <= %s
            ORDER BY effective_at DESC, id DESC LIMIT 1
            """, (row["user_id"], end)).fetchone()
        job = None
        if plan and start < end:
            job = enqueue(db, user_id=row["user_id"], owner_name=row["username"],
                          kind="DAILY", day=day, plan=plan["plan"], start=start, end=end)
        db.execute("UPDATE auth.preferences SET next_run_at = %s WHERE user_id = %s",
                   (midnight(today + timedelta(days=1), zone), row["user_id"]))
    if job:
        notify_generation(job)
    return True


def main():
    while True:
        try:
            if schedule_one():
                continue
        except Error:
            logger.exception("Could not schedule generation")
        time.sleep(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
