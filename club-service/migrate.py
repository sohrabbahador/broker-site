"""انتقال یک‌باره‌ی باشگاه از Postgres به MongoDB. چیزی را از Postgres پاک یا عوض نمی‌کند.
اجرای دوباره بی‌خطر است. هیچ اطلاعات مخاطبی در لاگ چاپ نمی‌شود."""
import os
import sys

import psycopg
from pymongo import MongoClient


def main():
    pg_url = os.environ["DATABASE_URL"].strip().replace("postgres://", "postgresql://", 1)
    db = MongoClient(os.environ["MONGODB_URI"].strip(), serverSelectionTimeoutMS=15000)["broker_database"]

    with psycopg.connect(pg_url, connect_timeout=20) as conn:
        contacts = conn.execute("SELECT id, phone_digits, payload, updated_at FROM club_contacts").fetchall()
        deletions = conn.execute("SELECT id, deleted_at FROM club_contact_deletions").fetchall()

    db["club_contacts"].create_index("phone_digits", unique=True)

    # نسخه‌ی خام پشتیبان
    for cid, pid, payload, stamp in contacts:
        db["club_backup_contacts"].replace_one(
            {"_id": cid}, {"phone_digits": pid, "payload": payload, "updated_at": stamp}, upsert=True)
    for cid, deleted_at in deletions:
        db["club_backup_deletions"].replace_one({"_id": cid}, {"deleted_at": deleted_at}, upsert=True)

    # داده‌ی اصلی: اگر رکوردی از قبل باشد بازنویسی نمی‌شود
    for cid, deleted_at in deletions:
        db["club_contact_deletions"].update_one({"_id": cid}, {"$setOnInsert": {"deleted_at": deleted_at}}, upsert=True)
    removed = {d["_id"] for d in db["club_contact_deletions"].find({}, {"_id": 1})}
    for cid, pid, payload, stamp in contacts:
        if cid not in removed:
            db["club_contacts"].update_one(
                {"_id": cid}, {"$setOnInsert": {"phone_digits": pid, "payload": payload, "updated_at": stamp}}, upsert=True)

    have = {d["_id"] for d in db["club_contacts"].find({}, {"_id": 1})}
    saved = {d["_id"] for d in db["club_backup_contacts"].find({}, {"_id": 1})}
    ids = {row[0] for row in contacts}
    missing = ids - have - removed
    print(f"Postgres: {len(contacts)} contacts, {len(deletions)} deletions")
    print(f"MongoDB:  {len(ids & have)} contacts, backup {len(ids & saved)}")
    if missing or ids - saved:
        sys.exit("FAILED: some records are missing")
    print("OK")


if __name__ == "__main__":
    main()
