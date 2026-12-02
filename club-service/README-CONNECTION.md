# اتصال امن باشگاه مشتریان BROKER AMLAK

## Render Web Service
- Root Directory: `club-service`
- Build Command: `pip install -r requirements.txt`
- Start Command: `uvicorn main:app --host 0.0.0.0 --port $PORT`

## Environment Variables
این متغیرها باید در سرویس مستقل باشگاه تنظیم شوند:
- `DATABASE_URL`: آدرس دیتابیس PostgreSQL
- `CLUB_API_KEY`: کلید قوی و محرمانه برای مسیرهای API قدیمی/داخلی
- `CLUB_ADMIN_PASSWORD`: رمز ورود مدیر باشگاه
- `CLUB_SESSION_SECRET`: یک راز تصادفی قوی، حداقل ۳۲ کاراکتر

پس از تنظیم متغیرها سرویس را Deploy کنید. مسیر `/health` باید پاسخ `ok: true` بدهد.

## اتصال از پنل سایت
در پنل BROKER AMLAK وارد «باشگاه مشتریان» شوید، «ورود و اتصال ابری» را بزنید و رمز `CLUB_ADMIN_PASSWORD` را وارد کنید. رمز مدیر در مرورگر ذخیره نمی‌شود؛ فقط توکن نشست موقت در `sessionStorage` نگهداری می‌شود. نشست پس از ۸ ساعت منقضی می‌شود.

## محدوده تغییر
این سرویس فقط برای باشگاه مشتریان است. ربات‌های بله، مشتریان معاملاتی و فایل‌های ملکی در این بسته تغییر داده نشده‌اند.
