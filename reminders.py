from datetime import date, datetime, timezone

from models import Invoice
from schemas import ReminderPreview


def build_reminder(invoice: Invoice, today: date | None = None) -> ReminderPreview:
    today = today or datetime.now(timezone.utc).date()
    days_overdue = (today - invoice.due_date).days
    if days_overdue < 1:
        raise ValueError("A reminder can only be generated for an overdue invoice.")

    if days_overdue <= 7:
        stage = "first"
        opening = "This is a friendly reminder that"
        closing = "Please let me know if you have already sent the payment."
    elif days_overdue <= 14:
        stage = "second"
        opening = "I wanted to follow up again because"
        closing = "Could you let me know when we can expect payment?"
    else:
        stage = "final"
        opening = "I’m following up once more regarding"
        closing = (
            "Please arrange payment or contact me to discuss this invoice. "
            "If you have already paid, please disregard this message."
        )

    amount = f"{invoice.currency} {invoice.amount:,.2f}"
    due_date = invoice.due_date.isoformat()
    subject = f"Payment reminder: invoice #{invoice.id}"
    body = (
        f"Hello {invoice.client.name},\n\n"
        f"{opening} invoice #{invoice.id} for {invoice.description} "
        f"({amount}) was due on {due_date} and is now {days_overdue} "
        f"day(s) overdue.\n\n"
        f"{closing}\n\n"
        "Thank you,\n"
        "Your billing team"
    )
    return ReminderPreview(
        invoice_id=invoice.id,
        stage=stage,
        days_overdue=days_overdue,
        subject=subject,
        body=body,
    )
