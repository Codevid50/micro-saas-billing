# AutoInvoicing — Multi-Tenant Billing & Payment Automation SaaS

A full-stack, multi-tenant invoicing and payment collection platform built with **FastAPI**, **SQLAlchemy**, **Lemon Squeezy**, and **Resend**. Authenticated users can generate dynamic hosted checkout links, dispatch automated invoice emails to clients, and track real-time payment statuses via webhook synchronization.

## Live Demo
- **Web Dashboard:** `https://your-service-name.onrender.com/`
- **Interactive API Docs (Swagger UI):** `https://your-service-name.onrender.com/docs`

---

## Key Features
- **Multi-Tenant Architecture:** Strict user-level isolation ensuring accounts only access their own clients, invoices, and payment statuses.
- **One-Click Instant Invoicing (`POST /invoices/instant`):** Resolves or creates client records, generates a single-use Lemon Squeezy checkout URL, persists the invoice, and sends a formatted payment email in a single API call.
- **Automated Payment Webhooks:** Listens for Lemon Squeezy `order_created` events with HMAC signature verification to automatically transition invoices from `unpaid` / `overdue` to `paid`.
- **JWT Authentication:** OAuth2 password flow with hashed credentials and Bearer token authorization.
- **Single-File Responsive Dashboard:** Lightweight Tailwind CSS + Vanilla JS frontend served directly by FastAPI (`static/index.html`) for managing invoices and checkout links.

---

## Tech Stack
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic
- **Database & ORM:** SQLAlchemy 2.0, PostgreSQL (`psycopg`), SQLite (local fallback)
- **Payments:** Lemon Squeezy API & Webhooks
- **Transactional Email:** Resend API
- **Frontend:** HTML5, Tailwind CSS, Vanilla JavaScript
- **Deployment:** Render

---

## Project Structure
```text
├── main.py              # FastAPI app, routes, auth, checkout & webhook endpoints
├── database.py          # SQLAlchemy engine, session management & Postgres URL normalization
├── models.py            # Multi-tenant User, Client, and Invoice ORM models
├── schemas.py           # Pydantic request/response validation schemas
├── mailer.py            # Resend transactional email integration
├── static/
│   └── index.html       # Single-file billing dashboard UI
├── requirements.txt     # Python dependencies
└── README.md