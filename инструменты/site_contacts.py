#!/usr/bin/env python3
"""site_contacts: собрать опубликованные контакты с сайтов компаний.

Пример:
  python3 site_contacts.py --domains example.ru mycompany.com --out contacts.csv
  python3 site_contacts.py --csv base.csv --column site --out contacts.csv

Для каждого домена: главная + страницы контактов → опубликованные email и телефоны → MX.
Правило честности: ничего не выдумывает; нет на сайте — «не найден».
Опционально: переменная CURL_IFACE=en0, если сайты нужно открывать через конкретный интерфейс.
"""
import argparse
import csv
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+7[\s(]?\d{3}[)\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
BAD_EMAIL = re.compile(r"example|sentry|wixpress|u-widget|\.png|\.jpg|@2x|@3x|no-?reply|noreply", re.I)
CONTACT_PATHS = ["", "contacts", "kontakty", "kontakt", "contact", "about", "o-nas"]


def fetch_site(domain):
    url = domain if domain.startswith("http") else "https://" + domain
    base = url.rstrip("/")
    iface = ["--interface", os.environ["CURL_IFACE"]] if os.environ.get("CURL_IFACE") else []
    emails, phones, pages = set(), set(), 0
    for p in CONTACT_PATHS:
        if pages >= 4:
            break
        r = subprocess.run(
            ["curl", "-sSL", *iface, "--connect-timeout", "6", "--max-time", "15",
             "-A", "Mozilla/5.0", f"{base}/{p}" if p else base],
            capture_output=True, text=True, errors="replace", timeout=25)
        html = r.stdout or ""
        if len(html) < 200:
            continue
        pages += 1
        for e in EMAIL_RE.findall(html):
            if not BAD_EMAIL.search(e):
                emails.add(e.lower())
        for ph in PHONE_RE.findall(html):
            phones.add(re.sub(r"\s+", " ", ph).strip())
    return emails, phones, pages > 0


def mx_ok(domain):
    try:
        r = subprocess.run(["dig", "@8.8.8.8", "+short", "+time=4", "+tries=1", "MX", domain],
                           capture_output=True, text=True, timeout=8)
        return bool(r.stdout.strip())
    except Exception:
        return False


def one(domain):
    emails, phones, ok = fetch_site(domain)
    emails, phones = sorted(emails)[:5], sorted(phones)[:3]
    return {"domain": domain, "site_ok": ok, "emails": emails, "phones": phones,
            "mx": mx_ok(emails[0].split("@")[1]) if emails else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domains", nargs="*", default=[])
    ap.add_argument("--csv", type=Path, help="CSV с доменами/сайтами")
    ap.add_argument("--column", default="site", help="колонка с доменами в CSV")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()

    domains = list(a.domains)
    if a.csv:
        with open(a.csv, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                v = (row.get(a.column) or "").strip()
                if v:
                    domains.append(re.sub(r"^https?://(www\.)?", "", v).split("/")[0])
    domains = list(dict.fromkeys(d for d in domains if d))
    if not domains:
        ap.error("нет доменов")

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        rows = list(ex.map(one, domains))
        for r in rows:
            print(f"  {r['domain']}: email {len(r['emails'])}, MX {r['mx']}", flush=True)

    with a.out.open("x", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["domain", "site_ok", "emails", "mx", "phones"])
        for r in rows:
            w.writerow([r["domain"], r["site_ok"], ", ".join(r["emails"]) or "не найден",
                        r["mx"] if r["mx"] is not None else "—",
                        ", ".join(r["phones"]) or "не найден"])
    print(f"Готово: {a.out} — доменов {len(rows)}", flush=True)


if __name__ == "__main__":
    main()
