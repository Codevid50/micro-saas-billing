from dotenv import load_dotenv
load_dotenv()  # MUST be at the very top before local imports!

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import partial
from typing import Annotated
import os
import hmac
import hashlib
import httpx

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Header, status
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from auth import (
    AuthConfigurationError,
    PasswordHashError,
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from database import Base, engine, get_db
from jobs import mark_overdue_invoices
from mailer import send_invoice_email
from models import Client, Invoice, User
from reminders import build_reminder
from schemas import (
    ClientCreate,
    ClientRead,
    InvoiceCreate,
    InvoiceRead,
    InstantInvoiceCreate,
    ReminderPreview,
    Token,
    UserCreate,
    UserRead,
)

LEMON_API_KEY = os.getenv("LEMON_SQUEEZY_API_KEY", "")
LEMON_STORE_ID = os.getenv("LEMON_STORE_ID", "")
LEMONSQUEEZY_SIGNING_SECRET = os.getenv("LEMONSQUEEZY_SIGNING_SECRET", "")

def _ensure_checkout_url_column(bind=engine) -> None:
    inspector = inspect(bind)
    if inspector.has_table("invoices") and "checkout_url" not in {
        column["name"] for column in inspector.get_columns("invoices")
    }:
        with bind.begin() as connection:
            connection.execute(
                text("ALTER TABLE invoices ADD COLUMN checkout_url VARCHAR(500)")
            )


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    _ensure_checkout_url_column()
    yield


app = FastAPI(title="Billing Follow-up API (Multi-Tenant)", lifespan=lifespan)
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


# --- Auth Endpoints ---

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def serve_dashboard():
    return FileResponse("static/index.html")

@app.post("/signup", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def signup(payload: UserCreate, db: DbSession):
    existing_user = db.scalars(select(User).where(User.email == payload.email)).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    
    try:
        hashed_pwd = hash_password(payload.password)
    except PasswordHashError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable",
        ) from None

    user = User(email=payload.email, hashed_password=hashed_pwd)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        ) from None
    db.refresh(user)
    return user


@app.post("/token", response_model=Token)
def login(
    db: DbSession,
    username: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
):
    user = db.scalars(select(User).where(User.email == username)).first()
    if not user or not verify_password(password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    try:
        access_token = create_access_token(data={"sub": user.email})
    except AuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured",
        ) from None
    return {"access_token": access_token, "token_type": "bearer"}


# --- Client Endpoints (Scoped to Current User) ---

@app.post("/clients/", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(payload: ClientCreate, current_user: CurrentUser, db: DbSession):
    client = Client(name=payload.name, email=payload.email, user_id=current_user.id)
    db.add(client)
    db.commit()
    db.refresh(client)
    return client


@app.get("/clients/", response_model=list[ClientRead])
def list_clients(current_user: CurrentUser, db: DbSession):
    return db.scalars(
        select(Client).where(Client.user_id == current_user.id).order_by(Client.id)
    ).all()


# --- Invoice Endpoints (Scoped to Current User) ---

@app.post("/invoices/", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
def create_invoice(payload: InvoiceCreate, current_user: CurrentUser, db: DbSession):
    client = db.scalars(
        select(Client).where(Client.id == payload.client_id, Client.user_id == current_user.id)
    ).first()
    
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found or does not belong to you")

    invoice = Invoice(
        user_id=current_user.id,
        client_id=payload.client_id,
        description=payload.description,
        amount=payload.amount,
        currency=payload.currency,
        due_date=payload.due_date,
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


async def _create_lemonsqueezy_checkout(invoice: Invoice, user_id: int) -> str:
    if not LEMON_API_KEY or not LEMON_STORE_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Lemon Squeezy is not configured",
        )

    payload = {
        "data": {
            "type": "checkouts",
            "attributes": {
                "custom_price": int(invoice.amount * 100),
                "checkout_data": {
                    "custom": {
                        "invoice_id": str(invoice.id),
                        "user_id": str(user_id),
                    }
                },
                "product_options": {
                    "name": f"Invoice #{invoice.id}",
                    "description": invoice.description or f"Billing Invoice #{invoice.id}",
                },
            },
            "relationships": {
                "store": {"data": {"type": "stores", "id": str(LEMON_STORE_ID)}},
                "variant": {"data": {"type": "variants", "id": "2353614"}},
            },
        }
    }
    headers = {
        "Authorization": f"Bearer {LEMON_API_KEY}",
        "Content-Type": "application/vnd.api+json",
        "Accept": "application/vnd.api+json",
    }

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.lemonsqueezy.com/v1/checkouts",
                json=payload,
                headers=headers,
            )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to create Lemon Squeezy checkout",
        ) from exc

    if response.status_code != 201:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Lemon Squeezy error: {response.text}",
        )

    try:
        checkout_url = response.json()["data"]["attributes"]["url"]
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Lemon Squeezy returned an invalid checkout response",
        ) from exc

    if not isinstance(checkout_url, str) or not checkout_url or len(checkout_url) > 500:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Lemon Squeezy returned an invalid checkout URL",
        )
    return checkout_url


@app.post("/invoices/instant", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
async def create_instant_invoice(
    payload: InstantInvoiceCreate,
    current_user: CurrentUser,
    db: DbSession,
):
    # Smart lookup: reuse client if email already exists for this user
    client = db.scalars(
        select(Client).where(
            Client.user_id == current_user.id,
            Client.email == str(payload.client_email),
        )
    ).first()

    if not client:
        client = Client(
            user_id=current_user.id,
            name=payload.client_name,
            email=str(payload.client_email),
        )
        db.add(client)
        db.flush()

    invoice = Invoice(
        user_id=current_user.id,
        client_id=client.id,
        description=payload.description,
        amount=payload.amount,
        currency=payload.currency,
        due_date=payload.due_date,
    )
    db.add(invoice)
    db.flush()

    try:
        invoice.checkout_url = await _create_lemonsqueezy_checkout(invoice, current_user.id)
        db.commit()
    except HTTPException:
        db.rollback()
        raise

    db.refresh(invoice)
    
    email_sent = await run_in_threadpool(
        partial(
            send_invoice_email,
            to_email=client.email,
            client_name=client.name,
            invoice_id=invoice.id,
            amount=f"{invoice.amount:.2f}",
            currency=invoice.currency,
            due_date=invoice.due_date.isoformat(),
            checkout_url=invoice.checkout_url,
        )
    )
    if not email_sent:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Invoice was created, but the email could not be sent",
        )
    return invoice


@app.get("/invoices/", response_model=list[InvoiceRead])
def list_invoices(current_user: CurrentUser, db: DbSession):
    return db.scalars(
        select(Invoice).where(Invoice.user_id == current_user.id).order_by(Invoice.id)
    ).all()


@app.post("/invoices/{invoice_id}/mark-paid", response_model=InvoiceRead)
def mark_invoice_paid(invoice_id: int, current_user: CurrentUser, db: DbSession):
    invoice = db.scalars(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == current_user.id)
    ).first()
    
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    
    invoice.status = "paid"
    db.commit()
    db.refresh(invoice)
    return invoice


@app.get("/invoices/{invoice_id}/reminder", response_model=ReminderPreview)
def preview_reminder(invoice_id: int, current_user: CurrentUser, db: DbSession):
    invoice = db.scalars(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == current_user.id)
    ).first()
    
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    
    if invoice.status != "overdue":
        raise HTTPException(
            status_code=409, detail="Reminders are available for overdue invoices only"
        )
    
    try:
        return build_reminder(invoice, today=datetime.now(timezone.utc).date())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# --- Lemon Squeezy Payment Integration ---

@app.post("/invoices/{invoice_id}/pay")
async def create_lemonsqueezy_checkout(invoice_id: int, current_user: CurrentUser, db: DbSession):
    invoice = db.scalars(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == current_user.id)
    ).first()
    
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    
    if invoice.status == "paid":
        raise HTTPException(status_code=400, detail="Invoice is already paid")

    invoice.checkout_url = await _create_lemonsqueezy_checkout(invoice, current_user.id)
    db.commit()
    db.refresh(invoice)
    return {"checkout_url": invoice.checkout_url}


@app.post("/webhook/lemonsqueezy")
async def lemonsqueezy_webhook(
    request: Request,
    db: DbSession,
    x_signature: str = Header(None)
):
    if not x_signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing X-Signature header"
        )

    payload_bytes = await request.body()
    secret = LEMONSQUEEZY_SIGNING_SECRET.encode("utf-8")
    computed_signature = hmac.new(
        secret,
        msg=payload_bytes,
        digestmod=hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(computed_signature, x_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid signature"
        )

    try:
        import json
        event = json.loads(payload_bytes.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid payload: {str(e)}")

    meta = event.get("meta", {})
    event_name = meta.get("event_name")
    
    if event_name == "order_created":
        custom_data = meta.get("custom_data", {})
        invoice_id = custom_data.get("invoice_id")
        
        if invoice_id:
            invoice = db.scalars(select(Invoice).where(Invoice.id == int(invoice_id))).first()
            if invoice and invoice.status != "paid":
                invoice.status = "paid"
                db.commit()

    return {"status": "success"}


# --- Admin Management Endpoints ---

@app.post("/admin/check-overdue", status_code=status.HTTP_200_OK)
def manual_trigger_overdue_check(current_user: CurrentUser, db: DbSession):
    try:
        mark_overdue_invoices()
        return {
            "status": "success",
            "message": "Overdue invoice check executed successfully."
        }
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to execute overdue check: {str(exc)}"
        )