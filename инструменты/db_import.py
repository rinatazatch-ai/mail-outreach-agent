#!/usr/bin/env python3
"""db_import: импорт собранных компаний в SQLite с дедупликацией.

Пример:
  python3 db_import.py --db проекты/x/база/companies.db --csv gis-result.csv \
      --product myproduct --source 2gis

Дедупликация (в этом порядке): gis_firm_id → домен → телефон → название+город.
Существующие компании не дублируются: новые факты (email, телефон, источник) дописываются.
Перед запуском: создайте базу из база/schema.sql; перед большими импортами — резервная копия.
"""
import argparse
import csv
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

OPF = re.compile(r"\b(ооо|оао|пао|ао|зао|ип|гк)\b|[«»\"']", re.I)


def norm_name(s):
    return re.sub(r"\s+", " ", OPF.sub("", (s or "").lower())).strip()


def norm_domain(site):
    if not site:
        return ""
    d = re.sub(r"^https?://(www\.)?", "", site.strip()).split("/")[0].lower()
    return d if "." in d and " " not in d else ""


def norm_phone(p):
    digits = re.sub(r"\D", "", p or "")
    return digits[-10:] if len(digits) >= 10 else ""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def find_company(db, gis_id, domain, phone, name_n, city):
    if gis_id:
        r = db.execute("SELECT id FROM companies WHERE gis_firm_id=?", (gis_id,)).fetchone()
        if r:
            return r[0], "gis_id"
    if domain:
        r = db.execute("SELECT id FROM companies WHERE domain=? AND status<>'merged'", (domain,)).fetchone()
        if r:
            return r[0], "domain"
    if phone:
        r = db.execute("SELECT id FROM companies WHERE phone=? AND status<>'merged'", (phone,)).fetchone()
        if r:
            return r[0], "phone"
    r = db.execute("SELECT id FROM companies WHERE name_norm=? AND COALESCE(city,'')=COALESCE(?,'') AND status<>'merged'",
                   (name_n, city)).fetchone()
    return (r[0], "name+city") if r else (None, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--csv", required=True, type=Path, help="CSV из gis_collect или совместимый")
    ap.add_argument("--product", required=True, help="код продукта/проекта")
    ap.add_argument("--source", default="2gis")
    ap.add_argument("--apply", action="store_true", help="без флага — только показать план")
    a = ap.parse_args()

    db = sqlite3.connect(a.db)
    db.execute("PRAGMA foreign_keys=ON")
    ts = now()
    stats = {"read": 0, "new": 0, "merged": 0, "by": {}}
    rows = list(csv.DictReader(open(a.csv, encoding="utf-8")))
    for row in rows:
        stats["read"] += 1
        name = (row.get("name") or "").strip()
        if not name:
            continue
        domain = norm_domain(row.get("site") or row.get("domain") or "")
        phone = norm_phone(row.get("phone") or "")
        name_n = norm_name(name)
        city = (row.get("city") or "").strip()
        gis_url = row.get("gis_url") or ""
        gis_id = gis_url.rsplit("/", 1)[-1] if gis_url else ""
        cid, how = find_company(db, gis_id, domain, phone, name_n, city)
        stats["by"][how or "new"] = stats["by"].get(how or "new", 0) + 1
        if cid:
            stats["merged"] += 1
            cur = db.execute("SELECT sources FROM companies WHERE id=?", (cid,))
            sources = json.loads(cur.fetchone()[0] or "[]")
            if a.source not in sources:
                sources.append(a.source)
            db.execute("UPDATE companies SET updated_at=?, sources=? WHERE id=?",
                       (ts, json.dumps(sources, ensure_ascii=False), cid))
        else:
            stats["new"] += 1
            cur = db.execute(
                "INSERT INTO companies(name,name_norm,domain,site,city,address,industry,description,"
                "product,source_first,sources,hh_employer_id,gis_firm_id,phone,telegram,vk,email_main,"
                "stage,status,first_seen_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (name, name_n, domain or None, (row.get("site") or "").strip() or None, city or None,
                 (row.get("address") or "").strip() or None, (row.get("rubrics") or "").strip() or None,
                 (row.get("description") or "").strip() or None, a.product, a.source,
                 json.dumps([a.source]), None, gis_id or None, phone or None,
                 (row.get("telegram") or "").strip() or None, (row.get("vk") or "").strip() or None,
                 (row.get("email") or "").strip() or None, "parsed", "active", ts, ts))
            cid = cur.lastrowid
            db.execute("INSERT INTO events(company_id,ts,type,source) VALUES(?,?,?,?)",
                       (cid, ts, "parsed", a.source))
        email = (row.get("email") or "").strip().lower()
        if email and "@" in email:
            db.execute("INSERT OR IGNORE INTO emails(company_id,email,source,first_seen_at) VALUES(?,?,?,?)",
                       (cid, email, a.source, ts))
    if not a.apply:
        db.rollback()
        print(json.dumps(stats, ensure_ascii=False))
        print("План без записи (изменения откачены). Для импорта добавьте --apply (сначала резервная копия).")
        return
    print(json.dumps(stats, ensure_ascii=False))
    db.commit()
    print(f"Импортировано: новых {stats['new']}, дополнено {stats['merged']}. База: {a.db}")


if __name__ == "__main__":
    main()
