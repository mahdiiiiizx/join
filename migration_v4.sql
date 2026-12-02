-- یک‌بار در Supabase (SQL Editor) اجرا کنید
-- جدول دکمه‌ی «لیست خرید‌ها» — کاملاً مستقل از جوین اجباری (جدول channels)؛
-- فقط یک بازه‌ی تاریخ شمسی + لینک/اسم/آیدی گروه که ادمین دستی ثبت می‌کند.
-- هر ردیف ۳۰ روز بعد از ساخت خودکار حذف می‌شود (توسط shoplist.sweep در خود ربات).

create table if not exists shopping_entries (
    id bigint generated always as identity primary key,
    start_day integer not null,
    end_day integer not null,
    jalali_month integer not null,
    jalali_year integer not null,
    group_link text not null,
    group_name text not null,
    owner_id text not null,
    created_at timestamptz not null default now()
);
