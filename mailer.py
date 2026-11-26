import logging
import os
from html import escape

import resend

logger = logging.getLogger(__name__)
FROM_EMAIL = os.getenv("FROM_EMAIL", "Billing <onboarding@resend.dev>")


def send_invoice_email(
    to_email: str,
    client_name: str,
    invoice_id: int,
    amount: str,
    currency: str,
    due_date: str,
    checkout_url: str | None,
    is_overdue: bool = False,
) -> bool:
    """Sends either an initial invoice or an overdue reminder with a direct Pay Now button."""
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.error("RESEND_API_KEY is missing.")
        return False

    resend.api_key = api_key

    subject = (
        f"OVERDUE: Invoice #{invoice_id} ({currency} {amount})"
        if is_overdue
        else f"Invoice #{invoice_id} ({currency} {amount}) — Due {due_date}"
    )

    heading = (
        f"Hi {escape(client_name)}, your invoice is overdue."
        if is_overdue
        else f"Hi {escape(client_name)}, here is your new invoice."
    )

    pay_button = (
        f'''<p style="margin: 24px 0;"><a href="{escape(checkout_url, quote=True)}" style="background-color: #111827; color: #ffffff; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: bold;">Pay {escape(currency)} {escape(amount)} Now →</a></p>'''
        if checkout_url
        else ""
    )

    html_body = f"""
    <div style="font-family: sans-serif; max-width: 520px; margin: auto; color: #1f2937;">
        <h2>{heading}</h2>
        <p><strong>Invoice #:</strong> {invoice_id}</p>
        <p><strong>Amount Due:</strong> {escape(currency)} {escape(amount)}</p>
        <p><strong>Due Date:</strong> {escape(due_date)}</p>
        {pay_button}
        <p style="font-size: 12px; color: #6b7280;">Status updates automatically once paid.</p>
    </div>
    """

    try:
        resend.Emails.send({
            "from": FROM_EMAIL,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
        })
        logger.info("Email sent for Invoice #%s to %s", invoice_id, to_email)
        return True
    except Exception as exc:
        logger.error("Failed to send email for Invoice #%s: %s", invoice_id, exc)
        return False