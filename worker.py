from dotenv import load_dotenv
load_dotenv()

from apscheduler.schedulers.blocking import BlockingScheduler
from jobs import mark_overdue_invoices

def run_scheduler():
    scheduler = BlockingScheduler(timezone="UTC")
    
    # Schedule overdue checks to run every hour in production
    scheduler.add_job(
        mark_overdue_invoices,
        trigger="interval",
        hours=1,
        id="mark-overdue-invoices",
        replace_existing=True,
        coalesce=True,
        misfire_grace_time=3600,
    )
    
    print("🚀 Dedicated background worker scheduler started successfully.")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("🛑 Background worker scheduler stopped.")

if __name__ == "__main__":
    run_scheduler()