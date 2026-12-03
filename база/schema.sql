-- Единая база компаний: 2ГИС + HH + все прошлые волны + CRM.
-- Один файл companies.db, SQLite. Схема идемпотентна: CREATE IF NOT EXISTS.
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- ── Компании ────────────────────────────────────────────────────────────────
-- Одна строка = одна компания (юнит аутрича). Один филиал 2ГИС = одна строка,
-- филиалы одной сети с общим доменом/телефоном склеиваются dedupe-ом.
CREATE TABLE IF NOT EXISTS companies (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,           -- как показываем
    name_norm     TEXT NOT NULL,           -- для дедупа (нижний регистр, без ООО/кавычек)
    legal_name    TEXT,                    -- ООО «…», если известно
    domain        TEXT,                    -- нормализованный домен сайта
    site          TEXT,                    -- сайт как есть
    city          TEXT,
    region        TEXT,
    address       TEXT,
    industry      TEXT,                    -- отрасль: rubrics 2ГИС / industries HH
    rubrics       TEXT,                    -- сырые рубрики 2ГИС
    description   TEXT,                    -- описание/чем занимаются
    product       TEXT NOT NULL DEFAULT 'default',  -- код продукта/проекта, напр. 'myproduct' | 'hr' | 'other'
    source_first  TEXT,                    -- откуда пришла впервые
    sources       TEXT NOT NULL DEFAULT '[]', -- JSON-массив источников
    source_count  INTEGER NOT NULL DEFAULT 1,
    hh_employer_id TEXT,
    gis_firm_id   TEXT,
    phone         TEXT,
    telegram      TEXT,
    vk            TEXT,
    whatsapp      TEXT,
    email_main    TEXT,
    rating        REAL,
    reviews       INTEGER,
    stage         TEXT NOT NULL DEFAULT 'parsed',
    stage_rank    INTEGER NOT NULL DEFAULT 0,
    stage_at      TEXT,
    status        TEXT NOT NULL DEFAULT 'active',  -- active | rejected | stop | deal | bounced | merged
    merged_into   INTEGER REFERENCES companies(id),
    priority      TEXT,
    notes         TEXT,
    first_seen_at TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_companies_gis ON companies(gis_firm_id) WHERE gis_firm_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_companies_hh  ON companies(hh_employer_id) WHERE hh_employer_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_companies_name   ON companies(name_norm);
CREATE INDEX IF NOT EXISTS ix_companies_domain ON companies(domain);
CREATE INDEX IF NOT EXISTS ix_companies_phone  ON companies(phone);
CREATE INDEX IF NOT EXISTS ix_companies_city   ON companies(city);
CREATE INDEX IF NOT EXISTS ix_companies_stage  ON companies(stage_rank);
CREATE INDEX IF NOT EXISTS ix_companies_prod   ON companies(product);

-- Варианты названия (из разных источников и волн)
CREATE TABLE IF NOT EXISTS company_names (
    id         INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    name_norm  TEXT NOT NULL,
    source     TEXT,
    seen_at    TEXT NOT NULL,
    UNIQUE(company_id, name_norm)
);

-- Почты: сколько нашли, где, проверены ли
CREATE TABLE IF NOT EXISTS emails (
    id         INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    email      TEXT NOT NULL,
    source     TEXT,
    mx         TEXT,
    status     TEXT NOT NULL DEFAULT 'unknown', -- unknown | valid | risky | bounced
    used_at    TEXT,                            -- когда адрес уже получал наше письмо
    first_seen_at TEXT NOT NULL,
    UNIQUE(company_id, email)
);
CREATE INDEX IF NOT EXISTS ix_emails_email ON emails(email);

-- Люди: контакты ЛПР
CREATE TABLE IF NOT EXISTS contacts (
    id         INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name       TEXT,
    role       TEXT,
    email      TEXT,
    phone      TEXT,
    source     TEXT,
    seen_at    TEXT NOT NULL,
    UNIQUE(company_id, email, name)
);

-- Вакансии HH (повод для письма + доказательство, что компания нанимает)
CREATE TABLE IF NOT EXISTS vacancies (
    id            INTEGER PRIMARY KEY,
    company_id    INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    hh_vacancy_id TEXT UNIQUE,
    title         TEXT,
    url           TEXT,
    city          TEXT,
    salary        TEXT,
    quote         TEXT,       -- цитата задачи из вакансии
    query         TEXT,       -- по какому поисковому запросу нашли
    seen_at       TEXT
);

-- Письма: черновик/отправка
CREATE TABLE IF NOT EXISTS letters (
    id         INTEGER PRIMARY KEY,
    company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    email      TEXT,
    subject    TEXT,
    body       TEXT,
    wave       TEXT,          -- база/волна, напр. 2026-11-10
    source_file TEXT,
    status     TEXT NOT NULL DEFAULT 'prepared', -- prepared | sent | bounced
    created_at TEXT,
    sent_at    TEXT,
    UNIQUE(company_id, email, subject, wave)
);

-- Ответы и возражения (для аналитики, почему не берут)
CREATE TABLE IF NOT EXISTS replies (
    id          INTEGER PRIMARY KEY,
    company_id  INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    email       TEXT,
    received_at TEXT,
    kind        TEXT,         -- live | auto | bounce
    class       TEXT,         -- interest | video | price | no_need | no_profile | later | other
    body        TEXT,
    source_file TEXT,
    UNIQUE(company_id, received_at, email)
);

-- События по компании: полная история стадий
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    ts         TEXT NOT NULL,
    type       TEXT NOT NULL, -- parsed | contact_found | letter_prepared | sent | bounce | reply | video_sent | demo | deal | rejected | stop | merged
    source     TEXT,
    value      TEXT,          -- стадия/класс/что угодно для фильтра
    note       TEXT,
    ref        TEXT,          -- файл-источник
    payload    TEXT           -- JSON с деталями
);
CREATE INDEX IF NOT EXISTS ix_events_company ON events(company_id, ts);
CREATE INDEX IF NOT EXISTS ix_events_type ON events(type, ts);

-- Журнал импортов: что, когда, сколько
CREATE TABLE IF NOT EXISTS imports (
    id         INTEGER PRIMARY KEY,
    ts         TEXT NOT NULL,
    source     TEXT NOT NULL,
    file       TEXT,
    rows_read  INTEGER DEFAULT 0,
    created    INTEGER DEFAULT 0,
    merged     INTEGER DEFAULT 0,
    skipped    INTEGER DEFAULT 0,
    note       TEXT
);

-- ── Представления для аналитики ─────────────────────────────────────────────
DROP VIEW IF EXISTS v_companies;
CREATE VIEW v_companies AS
SELECT c.*,
       (SELECT COUNT(*) FROM emails e WHERE e.company_id = c.id)   AS emails_n,
       (SELECT COUNT(*) FROM contacts k WHERE k.company_id = c.id) AS contacts_n,
       (SELECT MAX(ts) FROM events ev WHERE ev.company_id = c.id)  AS last_event_at,
       (SELECT type FROM events ev WHERE ev.company_id = c.id ORDER BY ts DESC, id DESC LIMIT 1) AS last_event
FROM companies c;

DROP VIEW IF EXISTS v_funnel;
CREATE VIEW v_funnel AS
SELECT product, stage, stage_rank, COUNT(*) AS companies
FROM companies WHERE status <> 'merged'
GROUP BY product, stage, stage_rank
ORDER BY product, stage_rank;

DROP VIEW IF EXISTS v_cities;
CREATE VIEW v_cities AS
SELECT city, product, COUNT(*) AS companies,
       SUM(stage_rank >= 40) AS sent,
       SUM(stage_rank >= 50) AS replied,
       SUM(email_main IS NOT NULL) AS with_email
FROM companies WHERE status <> 'merged'
GROUP BY city, product ORDER BY companies DESC;

DROP VIEW IF EXISTS v_sources;
CREATE VIEW v_sources AS
SELECT source_first, product, COUNT(*) AS companies, SUM(stage_rank >= 40) AS sent
FROM companies WHERE status <> 'merged'
GROUP BY source_first, product ORDER BY companies DESC;

-- Кандидаты в дубли: одинаковый домен или телефон, но разные строки
DROP VIEW IF EXISTS v_dupe_candidates;
CREATE VIEW v_dupe_candidates AS
SELECT 'domain' AS key_kind, domain AS key_value, GROUP_CONCAT(id) AS ids, COUNT(*) AS n
FROM companies
WHERE domain IS NOT NULL AND status <> 'merged'
GROUP BY domain HAVING COUNT(*) > 1
UNION ALL
SELECT 'phone', phone, GROUP_CONCAT(id), COUNT(*)
FROM companies
WHERE phone IS NOT NULL AND status <> 'merged'
GROUP BY phone HAVING COUNT(*) > 1
UNION ALL
SELECT 'name', name_norm || '|' || COALESCE(city,''), GROUP_CONCAT(id), COUNT(*)
FROM companies
WHERE status <> 'merged'
GROUP BY name_norm, city HAVING COUNT(*) > 1;
