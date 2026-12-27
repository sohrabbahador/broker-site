import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from pymongo import MongoClient, UpdateOne
from pymongo.errors import DuplicateKeyError, PyMongoError

MONGODB_URI = (os.getenv("MONGODB_URI") or os.getenv("MONGO_URI") or "").strip()
CLUB_API_KEY = os.getenv("CLUB_API_KEY", "").strip()
CLUB_ADMIN_PASSWORD = os.getenv("CLUB_ADMIN_PASSWORD", "").strip()
CLUB_SESSION_SECRET = os.getenv("CLUB_SESSION_SECRET", "").strip()
SESSION_TTL_SECONDS = 8 * 60 * 60

app = FastAPI(title="BROKER AMLAK Club Customers API", version="1.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://broker-amlak.ir", "https://www.broker-amlak.ir"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Club-Key", "Authorization"],
)

class Contact(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    n: str = Field(min_length=1, max_length=180)
    p: str = Field(min_length=1, max_length=40)
    cat: str = Field(default="عمومی", max_length=80)
    note: str = Field(default="", max_length=5000)
    createdAt: int | float | None = None
    updatedAt: int | float | None = None
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    convertedTo: str | None = None
    convertedAt: int | float | None = None

    @field_validator("n", "p", "cat", "note")
    @classmethod
    def trim_text(cls, value: str) -> str:
        return value.strip()

class ContactsPayload(BaseModel):
    contacts: list[Contact] = Field(default_factory=list, max_length=10000)

class LoginPayload(BaseModel):
    password: str = Field(min_length=1, max_length=256)

def phone_digits(value: str) -> str:
    table = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return re.sub(r"\D", "", value.translate(table))

def require_key(x_club_key: str | None):
    if not CLUB_API_KEY:
        raise HTTPException(status_code=503, detail="CLUB_API_KEY is not configured")
    if not x_club_key or not hmac.compare_digest(x_club_key, CLUB_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid club API key")

def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")

def issue_panel_token() -> str:
    payload = b64url(json.dumps({"exp": int(time.time()) + SESSION_TTL_SECONDS, "nonce": secrets.token_hex(8)}, separators=(",", ":")).encode())
    signature = b64url(hmac.new(CLUB_SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).digest())
    return payload + "." + signature

def require_panel_session(authorization: str | None):
    if not CLUB_ADMIN_PASSWORD or len(CLUB_SESSION_SECRET) < 32:
        raise HTTPException(status_code=503, detail="Panel login is not securely configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Manager login required")
    token = authorization[7:].strip()
    try:
        payload_part, signature_part = token.split(".", 1)
        expected = b64url(hmac.new(CLUB_SESSION_SECRET.encode(), payload_part.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature_part, expected):
            raise ValueError("bad signature")
        raw = base64.urlsafe_b64decode(payload_part + "=" * (-len(payload_part) % 4))
        payload = json.loads(raw)
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("expired")
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired manager session") from exc

_client = None

def db():
    global _client
    if not MONGODB_URI:
        raise HTTPException(status_code=503, detail="MONGODB_URI is not configured")
    if _client is None:
        _client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=10000)
    return _client["broker_database"]

def ensure_schema():
    db()["club_contacts"].create_index("phone_digits", unique=True)

@app.on_event("startup")
def startup():
    ensure_schema()

@app.get("/health")
def health():
    try:
        db().command("ping")
        return {"ok": True, "service": "broker-amlak-club"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

@app.get("/club/contacts")
def get_contacts(x_club_key: str | None = Header(default=None, alias="X-Club-Key")):
    require_key(x_club_key)
    database = db()
    rows = database["club_contacts"].find().sort([("updated_at", -1), ("_id", 1)])
    deleted = database["club_contact_deletions"].find().sort("deleted_at", -1)
    return {"ok": True, "contacts": [row["payload"] for row in rows], "deleted_ids": [row["_id"] for row in deleted]}

@app.put("/club/contacts")
def upsert_contacts(data: ContactsPayload, x_club_key: str | None = Header(default=None, alias="X-Club-Key")):
    require_key(x_club_key)
    seen_ids, seen_phones, prepared = set(), set(), []
    for item in data.contacts:
        contact = item.model_dump()
        pid = phone_digits(contact["p"])
        if not pid:
            raise HTTPException(status_code=422, detail="A valid phone number is required")
        if contact["id"] in seen_ids or pid in seen_phones:
            raise HTTPException(status_code=409, detail="Duplicate contact id or phone number")
        seen_ids.add(contact["id"]); seen_phones.add(pid)
        stamp = float(contact.get("updatedAt") or contact.get("createdAt") or 0)
        prepared.append((contact["id"], pid, contact, stamp))
    database = db()

    # ذخیره‌ی گروهی: کل فهرست با چند درخواست، نه یک درخواست برای هر مخاطب
    writes = [
        UpdateOne(
            {"_id": contact_id},
            {"$set": {"phone_digits": pid, "payload": contact, "updated_at": stamp}},
            upsert=True,
        )
        for contact_id, pid, contact, stamp in prepared
    ]
    ids = [row[0] for row in prepared]

    def save(session):
        if writes:
            database["club_contacts"].bulk_write(writes, session=session)
            database["club_contact_deletions"].delete_many({"_id": {"$in": ids}}, session=session)

    # تراکنش: یا همه ذخیره می‌شوند یا هیچ‌کدام (مثل نسخه‌ی قبلی)
    try:
        with database.client.start_session() as session:
            session.with_transaction(save)
    except PyMongoError as exc:
        errors = (getattr(exc, "details", None) or {}).get("writeErrors", [])
        if isinstance(exc, DuplicateKeyError) or any(e.get("code") == 11000 for e in errors):
            raise HTTPException(status_code=409, detail="Duplicate contact id or phone number") from exc
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"ok": True, "saved": len(prepared)}

@app.delete("/club/contacts/{contact_id}", status_code=204)
def delete_contact(contact_id: str, x_club_key: str | None = Header(default=None, alias="X-Club-Key")):
    require_key(x_club_key)
    database = db()
    # اول ثبت حذف، بعد پاک کردن
    database["club_contact_deletions"].update_one({"_id": contact_id}, {"$set": {"deleted_at": time.time()}}, upsert=True)
    database["club_contacts"].delete_one({"_id": contact_id})
    return None

@app.post("/panel/login")
def panel_login(data: LoginPayload):
    if not CLUB_ADMIN_PASSWORD or len(CLUB_SESSION_SECRET) < 32:
        raise HTTPException(status_code=503, detail="Set CLUB_ADMIN_PASSWORD and a CLUB_SESSION_SECRET of at least 32 characters")
    if not hmac.compare_digest(data.password, CLUB_ADMIN_PASSWORD):
        raise HTTPException(status_code=401, detail="رمز مدیر نادرست است")
    return {"access_token": issue_panel_token(), "token_type": "bearer", "expires_in": SESSION_TTL_SECONDS}

@app.get("/panel/club/contacts")
def panel_get_contacts(authorization: str | None = Header(default=None, alias="Authorization")):
    require_panel_session(authorization)
    return get_contacts(CLUB_API_KEY)

@app.put("/panel/club/contacts")
def panel_upsert_contacts(data: ContactsPayload, authorization: str | None = Header(default=None, alias="Authorization")):
    require_panel_session(authorization)
    return upsert_contacts(data, CLUB_API_KEY)

@app.delete("/panel/club/contacts/{contact_id}", status_code=204)
def panel_delete_contact(contact_id: str, authorization: str | None = Header(default=None, alias="Authorization")):
    require_panel_session(authorization)
    return delete_contact(contact_id, CLUB_API_KEY)
