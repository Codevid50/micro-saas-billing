import logging
from datetime import date, datetime, timezone

from database import SessionLocal
from mailer import send_invoice_email
from models import Invoice

logger = logging.getLogger(__name__)


def mark_overdue_invoices(today: date | None = None) -> int:
    """Mark unpaid invoices overdue once their due date has passed and send email notifications."""
    cutoff = today or datetime.now(timezone.utc).date()

    updated_count = 0

    with SessionLocal() as db:
        try:
            # 1. Fetch overdue invoices past their due date
            overdue_invoices = (
                db.query(Invoice)
                .filter(Invoice.status == "unpaid", Invoice.due_date < cutoff)
                .all()
            )

            if not overdue_invoices:
                logger.info("No overdue invoices found for cutoff date %s", cutoff)
                return 0

            # 2. Process each invoice safely
            for invoice in overdue_invoices:
                invoice.status = "overdue"
                
                # Check client and email existence safely
                if invoice.client and invoice.client.email:
                    email_sent = send_invoice_email(
                        to_email=invoice.client.email,
                        client_name=invoice.client.name,
                        invoice_id=invoice.id,
                        amount=f"{invoice.amount:.2f}",
                        currency=invoice.currency,
                        due_date=invoice.due_date.isoformat(),
                        checkout_url=invoice.checkout_url,
                        is_overdue=True,
                    )
                    if not email_sent:
                        logger.error(
                            "Failed to send overdue email for Invoice #%s to %s",
                            invoice.id,
                            invoice.client.email,
                        )
                else:
                    logger.warning(
                        "Invoice #%s marked overdue but missing client email", invoice.id
                    )

                updated_count += 1

            # Save status updates to database
            db.commit()
            logger.info("Successfully marked %d invoice(s) as overdue", updated_count)

        except Exception as exc:
            db.rollback()
            logger.error("Error executing mark_overdue_invoices: %s", exc)
            raise exc

    return updated_count