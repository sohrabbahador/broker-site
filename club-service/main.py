import hmac
import json
import os
import re
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
CLUB_API_KEY = os.getenv("CLUB_API_KEY", "").strip()

app = FastAPI(title="BROKER AMLAK Club Customers API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://broker-amlak.ir", "https://www.broker-amlak.ir"],
    allow_credentials=False,
    allow_methods=["GET", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Club-Key"],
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

def phone_digits(value: str) -> str:
    table = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return re.sub(r"\D", "", value.translate(table))

def require_key(x_club_key: str | None):
    if not CLUB_API_KEY:
        raise HTTPException(status_code=503, detail="CLUB_API_KEY is not configured")
    if not x_club_key or not hmac.compare_digest(x_club_key, CLUB_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid club API key")

@contextmanager
def db():
    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL is not configured")
    url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    conn = psycopg.connect(url, connect_timeout=10)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def ensure_schema():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS club_contacts (
                id TEXT PRIMARY KEY,
                phone_digits TEXT NOT NULL UNIQUE,
                payload JSONB NOT NULL,
                updated_at DOUBLE PRECISION NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS club_contact_deletions (
                id TEXT PRIMARY KEY,
                deleted_at DOUBLE PRECISION NOT NULL
            )
        """)

@app.on_event("startup")
def startup():
    ensure_schema()

@app.get("/health")
def health():
    try:
        with db() as conn:
            conn.execute("SELECT 1")
        return {"ok": True, "service": "broker-amlak-club"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

@app.get("/club/contacts")
def get_contacts(x_club_key: str | None = Header(default=None, alias="X-Club-Key")):
    require_key(x_club_key)
    with db() as conn:
        rows = conn.execute(
            "SELECT payload FROM club_contacts ORDER BY updated_at DESC, id"
        ).fetchall()
        deleted = conn.execute(
            "SELECT id FROM club_contact_deletions ORDER BY deleted_at DESC"
        ).fetchall()
    return {"ok": True, "contacts": [row[0] for row in rows], "deleted_ids": [row[0] for row in deleted]}

@app.put("/club/contacts")
def upsert_contacts(
    data: ContactsPayload,
    x_club_key: str | None = Header(default=None, alias="X-Club-Key"),
):
    require_key(x_club_key)
    seen_ids, seen_phones = set(), set()
    prepared = []
    for item in data.contacts:
        contact = item.model_dump()
        pid = phone_digits(contact["p"])
        if not pid:
            raise HTTPException(status_code=422, detail="A valid phone number is required")
        if contact["id"] in seen_ids or pid in seen_phones:
            raise HTTPException(status_code=409, detail="Duplicate contact id or phone number")
        seen_ids.add(contact["id"])
        seen_phones.add(pid)
        stamp = float(contact.get("updatedAt") or contact.get("createdAt") or 0)
        prepared.append((contact["id"], pid, Jsonb(contact), stamp))
    with db() as conn:
        for row in prepared:
            conn.execute("""
                INSERT INTO club_contacts (id, phone_digits, payload, updated_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    phone_digits = EXCLUDED.phone_digits,
                    payload = EXCLUDED.payload,
                    updated_at = EXCLUDED.updated_at
            """, row)
            conn.execute("DELETE FROM club_contact_deletions WHERE id = %s", (row[0],))
    return {"ok": True, "saved": len(prepared)}

@app.delete("/club/contacts/{contact_id}", status_code=204)
def delete_contact(
    contact_id: str,
    x_club_key: str | None = Header(default=None, alias="X-Club-Key"),
):
    require_key(x_club_key)
    with db() as conn:
        conn.execute("DELETE FROM club_contacts WHERE id = %s", (contact_id,))
        conn.execute(
            "INSERT INTO club_contact_deletions (id, deleted_at) VALUES (%s, EXTRACT(EPOCH FROM NOW())) "
            "ON CONFLICT (id) DO UPDATE SET deleted_at = EXCLUDED.deleted_at",
            (contact_id,),
        )
    return None
