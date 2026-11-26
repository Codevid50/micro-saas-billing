import asyncio
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base
from jobs import mark_overdue_invoices
from main import _ensure_checkout_url_column, create_instant_invoice, mark_invoice_paid
from models import Client, Invoice, User
from reminders import build_reminder
from schemas import InstantInvoiceCreate


class BillingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        with self.session_factory() as db:
            user = User(
                email="owner@example.com",
                hashed_password="test-hash",
            )
            db.add(user)
            db.flush()
            client = Client(
                user_id=user.id,
                name="A Client",
                email="client@example.com",
            )
            db.add(client)
            db.flush()
            db.add_all(
                [
                    Invoice(
                        user_id=user.id,
                        client_id=client.id,
                        description="Design work",
                        amount=Decimal("125.00"),
                        currency="USD",
                        due_date=date(2026, 11, 4),
                    ),
                    Invoice(
                        user_id=user.id,
                        client_id=client.id,
                        description="Current invoice",
                        amount=Decimal("50.00"),
                        currency="USD",
                        due_date=date(2026, 11, 5),
                    ),
                    Invoice(
                        user_id=user.id,
                        client_id=client.id,
                        description="Already paid",
                        amount=Decimal("75.00"),
                        currency="USD",
                        due_date=date(2026, 11, 1),
                        status="paid",
                    ),
                ]
            )
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_overdue_job_only_updates_unpaid_invoices_past_due(self):
        with (
            patch("jobs.SessionLocal", self.session_factory),
            patch("jobs.send_invoice_email", return_value=True) as send_email,
        ):
            updated_count = mark_overdue_invoices(today=date(2026, 11, 5))

        with self.session_factory() as db:
            invoices = db.scalars(select(Invoice).order_by(Invoice.id)).all()

        self.assertEqual(updated_count, 1)
        self.assertEqual([invoice.status for invoice in invoices], ["overdue", "unpaid", "paid"])
        send_email.assert_called_once()
        self.assertTrue(send_email.call_args.kwargs["is_overdue"])

    def test_reminder_escalation_is_based_on_days_overdue(self):
        with self.session_factory() as db:
            invoice = db.scalar(select(Invoice).where(Invoice.id == 1))
            first = build_reminder(invoice, today=date(2026, 11, 5))
            second = build_reminder(invoice, today=date(2026, 11, 14))
            final = build_reminder(invoice, today=date(2026, 11, 20))

        self.assertEqual((first.stage, second.stage, final.stage), ("first", "second", "final"))
        self.assertIn("USD 125.00", first.body)

    def test_reminder_rejects_not_yet_overdue_dates(self):
        with self.session_factory() as db:
            invoice = db.scalar(select(Invoice).where(Invoice.id == 2))
            with self.assertRaises(ValueError):
                build_reminder(invoice, today=date(2026, 11, 5))

    def test_invoice_can_be_marked_paid(self):
        with self.session_factory() as db:
            user = db.scalar(select(User).where(User.id == 1))
            invoice = mark_invoice_paid(invoice_id=1, current_user=user, db=db)

        self.assertEqual(invoice.status, "paid")

    def test_instant_invoice_creates_checkout_and_sends_email(self):
        payload = InstantInvoiceCreate(
            client_name="New Client",
            client_email="new-client@example.com",
            description="Consulting",
            amount=Decimal("240.00"),
            due_date=date(2026, 12, 1),
        )
        with self.session_factory() as db:
            user = db.scalar(select(User).where(User.id == 1))
            with (
                patch(
                    "main._create_lemonsqueezy_checkout",
                    new=AsyncMock(return_value="https://checkout.example/invoice"),
                ) as create_checkout,
                patch("main.send_invoice_email", return_value=True) as send_email,
            ):
                invoice = asyncio.run(create_instant_invoice(payload, user, db))

        with self.session_factory() as db:
            saved_invoice = db.scalar(select(Invoice).where(Invoice.id == invoice.id))
            saved_client = db.scalar(select(Client).where(Client.id == invoice.client_id))

        self.assertEqual(saved_invoice.checkout_url, "https://checkout.example/invoice")
        self.assertEqual(saved_client.email, "new-client@example.com")
        create_checkout.assert_awaited_once()
        send_email.assert_called_once()
        self.assertEqual(send_email.call_args.kwargs["checkout_url"], saved_invoice.checkout_url)

    def test_existing_database_gets_checkout_url_column(self):
        legacy_engine = create_engine("sqlite://")
        try:
            with legacy_engine.begin() as connection:
                connection.execute(text("CREATE TABLE invoices (id INTEGER PRIMARY KEY)"))

            _ensure_checkout_url_column(legacy_engine)

            column_names = {
                column["name"] for column in inspect(legacy_engine).get_columns("invoices")
            }
            self.assertIn("checkout_url", column_names)
        finally:
            legacy_engine.dispose()


if __name__ == "__main__":
    unittest.main()
