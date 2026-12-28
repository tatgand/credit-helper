import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE generation_metadata (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE clients (
    client_id TEXT PRIMARY KEY, legal_form TEXT, industry TEXT, registration_date TEXT,
    annual_revenue INTEGER, current_debt_load INTEGER, has_account_in_bank INTEGER,
    account_open_date TEXT, okved_main TEXT, avg_monthly_turnover INTEGER,
    has_payroll_project INTEGER, has_active_overdue INTEGER,
    credit_score TEXT, notes TEXT, contact_phone TEXT
);
CREATE TABLE applications (
    application_id TEXT PRIMARY KEY, client_id TEXT, product_code TEXT,
    application_date TEXT, status TEXT, decision_date TEXT, amount_requested INTEGER,
    term_requested_months INTEGER, decision_reason_category TEXT
);
CREATE TABLE credit_products (
    contract_id TEXT PRIMARY KEY, client_id TEXT, product_code TEXT, product_name TEXT,
    contract_date TEXT, amount_initial INTEGER, principal_outstanding INTEGER,
    interest_rate REAL, term_months INTEGER, months_passed INTEGER,
    next_payment_date TEXT, next_payment_amount INTEGER, payment_schedule_type TEXT,
    overdue_days INTEGER, overdue_amount INTEGER, collateral_type TEXT,
    is_restructured INTEGER, restructuring_count INTEGER
);
"""

RECORDS = """
INSERT INTO generation_metadata VALUES ('today', '2026-03-01');
INSERT INTO clients VALUES
    ('C-100001','ИП','Торговля','2020-01-03',9000000,400000,1,'2021-01-03','47.11',
     700000,1,1,'A','private note','private phone'),
    ('C-100002','ООО','Строительство','2021-01-09',3000000,0,0,NULL,'41.20',
     NULL,0,0,'B','other note','other phone');
INSERT INTO applications VALUES
    ('Z-1','C-100001','BUSINESS_START','2025-01-01','Отказана','2025-01-04',900000,12,'scoring'),
    ('Z-2','C-100001','BUSINESS_OBOROT','2026-02-28','Принята',NULL,1000000,18,NULL),
    ('Z-3','C-100002','BUSINESS_START','2026-01-02','Одобрена','2026-01-04',800000,24,NULL);
INSERT INTO credit_products VALUES
    ('K-1','C-100001','BUSINESS_START','Бизнес-Старт','2025-11-01',500000,300000,
     18.5,12,4,'2026-03-01',43000,'annuity',0,0,'none',0,0),
    ('K-2','C-100001','BUSINESS_OBOROT','Бизнес-Оборот','2025-10-25',200000,100000,
     19,12,4,'2026-02-25',20000,'annuity',4,20000,'guarantee',1,1),
    ('K-3','C-100002','BUSINESS_LIMIT','Бизнес-Лимит','2025-09-10',2000000,987654,
     22,12,5,'2026-03-10',0,'annuity',25,0,'none',0,0);
"""


def create_snapshot(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA + RECORDS)
