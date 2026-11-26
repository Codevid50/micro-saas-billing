from datetime import date, datetime
from decimal import Decimal
from pydantic import BaseModel, EmailStr, Field, field_validator

# --- Auth & User Schemas ---
class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=4096)

    @field_validator("password")
    @classmethod
    def password_is_encodable(cls, value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Password must be valid UTF-8 text") from exc
        return value

class UserRead(BaseModel):
    id: int
    email: EmailStr
    created_at: datetime

    class Config:
        from_attributes = True

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"

# --- Existing Client & Invoice Schemas (Ensure they remain here) ---
class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr

class ClientRead(BaseModel):
    id: int
    name: str
    email: EmailStr
    created_at: datetime

    class Config:
        from_attributes = True

class InvoiceCreate(BaseModel):
    client_id: int
    description: str = Field(min_length=1, max_length=500)
    amount: Decimal = Field(gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    due_date: date

class InvoiceRead(BaseModel):
    id: int
    client_id: int
    description: str
    amount: Decimal
    currency: str
    due_date: date
    status: str
    created_at: datetime
    checkout_url: str | None = None

    class Config:
        from_attributes = True

class ReminderPreview(BaseModel):
    invoice_id: int
    stage: str
    days_overdue: int
    subject: str
    body: str


class InstantInvoiceCreate(BaseModel):
    client_name: str
    client_email: EmailStr
    description: str
    amount: Decimal
    currency: str = "USD"
    due_date: date