#!/usr/bin/env python3
"""hh-signals: HH -> сигналы -> компании -> контакты. Универсально для проектов АУТРИЧА.

Пример:
  python3 hh_signals.py --text "конструктор мебели" --days 14 --limit 10 \
      --out "hh-signals_$(date +%F)"

Выдача: signals.json, таблица.md, таблица.csv.
HH не отдаёт email/телефоны — они берутся с публичного сайта компании.
ЛПР скриптом не определяется: поле lpr заполняет агент только по публичному источнику.
"""
import argparse
import concurrent.futures
import csv
import json
import re
import subprocess
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

import os
HH = os.environ.get("HH_CMD", "hh")  # команда доступа к HH API, см. README
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+7[\s(]?\d{3}[)\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
BAD_EMAIL = re.compile(r"example|sentry|wixpress|u-widget|\.png|\.jpg|@2x|@3x|no-?reply", re.I)
CONTACT_PATHS = ["", "contacts", "kontakty", "kontakt", "contact", "about", "o-nas"]


def hh_get(path):
    r = subprocess.run([HH, "get", path], capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"_error": (r.stdout + r.stderr)[:300]}


def fetch_site(url):
    """Главная + страницы контактов; email/телефоны только опубликованные."""
    if not url:
        return {}
    if not url.startswith("http"):
        url = "https://" + url
    base = url.rstrip("/")
    emails, phones, pages = set(), set(), 0
    for p in CONTACT_PATHS:
        if pages >= 4:
            break
        r = subprocess.run(
            ["curl", "-sSL", *(["--interface", os.environ["CURL_IFACE"]] if os.environ.get("CURL_IFACE") else []), "--connect-timeout", "6",
             "--max-time", "15", "-A", "Mozilla/5.0", f"{base}/{p}" if p else base],
            capture_output=True, text=True, timeout=25)
        html = r.stdout or ""
        if len(html) < 200:
            continue
        pages += 1
        for e in EMAIL_RE.findall(html):
            if not BAD_EMAIL.search(e):
                emails.add(e.lower())
        for ph in PHONE_RE.findall(html):
            phones.add(re.sub(r"\s+", " ", ph).strip())
    return {"emails": sorted(emails)[:5], "phones": sorted(phones)[:3], "site_ok": pages > 0}


def mx_ok(domain):
    try:
        r = subprocess.run(["dig", "@8.8.8.8", "+short", "+time=4", "+tries=1", "MX", domain],
                           capture_output=True, text=True, timeout=8)
        return bool(r.stdout.strip())
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", action="append", required=True, help="Запрос по вакансиям (можно несколько)")
    ap.add_argument("--days", type=int, default=14, help="Свежесть вакансий, дней")
    ap.add_argument("--areas", default="", help="ID регионов HH через запятую; пусто = вся РФ")
    ap.add_argument("--pages", type=int, default=1, help="Страниц выдачи на запрос (по 100)")
    ap.add_argument("--limit", type=int, default=30, help="Максимум компаний в выдаче")
    ap.add_argument("--out", required=True, help="Папка результатов")
    ap.add_argument("--no-crawl", action="store_true", help="Не обходить сайты (быстрый прогон)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    date_from = (date.today() - timedelta(days=a.days)).isoformat()

    vacancies = {}
    for q in a.text:
        for page in range(a.pages):
            params = {"text": q, "search_field": "name", "date_from": date_from,
                      "per_page": 100, "page": page, "order_by": "publication_time"}
            if a.areas:
                params["area"] = a.areas.split(",")
            d = hh_get("/vacancies?" + urllib.parse.urlencode(params, doseq=True))
            if "_error" in d or "errors" in d:
                print(f"ОШИБКА HH ({q}): {d}", file=sys.stderr)
                continue
            for v in d.get("items", []):
                emp = v.get("employer") or {}
                if not emp.get("id"):
                    continue
                key = v["id"]
                if key not in vacancies:
                    vacancies[key] = {
                        "vacancy_id": key, "vacancy": v["name"], "vacancy_url": v.get("alternate_url"),
                        "published": v.get("published_at", "")[:10], "queries": [q],
                        "employer_id": emp["id"], "employer": emp.get("name"),
                        "city": (v.get("area") or {}).get("name"),
                    }
                elif q not in vacancies[key]["queries"]:
                    vacancies[key]["queries"].append(q)

    by_emp = {}
    for v in vacancies.values():
        by_emp.setdefault(v["employer_id"], []).append(v)
    print(f"Вакансий: {len(vacancies)}; работодателей: {len(by_emp)}")

    records = []
    for emp_id, vs in sorted(by_emp.items(), key=lambda kv: -len(kv[1]))[: a.limit]:
        ed = hh_get("/employers/" + emp_id)
        site = ed.get("site_url") or ""
        emails, phones, mx = [], [], None
        if not a.no_crawl and site:
            s = fetch_site(site)
            emails, phones = s.get("emails", []), s.get("phones", [])
            if emails:
                mx = mx_ok(emails[0].split("@")[1])
        records.append({
            "company": ed.get("name") or vs[0]["employer"],
            "description": (ed.get("description") or "")[:400],
            "city": vs[0]["city"], "industry": ", ".join(x["name"] for x in ed.get("industries", [])),
            "site": site, "hh_url": ed.get("alternate_url"),
            "emails": emails, "phones": phones, "mx": mx, "lpr": "не найден",
            "signals": [{"vacancy": v["vacancy"], "url": v["vacancy_url"], "published": v["published"],
                         "query": "+".join(v["queries"])} for v in vs],
        })
        print(f"  {records[-1]['company']}: {len(vs)} вакансий, email {len(emails)}, MX {mx}", flush=True)

    (out / "signals.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))

    cols = ["Компания", "Город", "Отрасль", "Сайт", "Вакансия", "Дата", "Запрос",
            "Email", "MX", "Телефоны", "ЛПР", "Ссылка HH"]
    with open(out / "таблица.csv", "w", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(cols)
        for r in records:
            for s in r["signals"]:
                w.writerow([r["company"], r["city"], r["industry"], r["site"], s["vacancy"],
                            s["published"], s["query"], ", ".join(r["emails"]) or "не найден",
                            r["mx"] if r["mx"] is not None else "—", ", ".join(r["phones"]) or "не найден",
                            r["lpr"], r["hh_url"]])
    lines = ["| " + " | ".join(cols[:-1]) + " |", "|" + "---|" * (len(cols) - 1)]
    for r in records:
        s = r["signals"][0]
        lines.append("| " + " | ".join(str(x) for x in [
            r["company"], r["city"], r["industry"], r["site"], s["vacancy"], s["published"], s["query"],
            ", ".join(r["emails"]) or "не найден", r["mx"] if r["mx"] is not None else "—",
            ", ".join(r["phones"]) or "не найден", r["lpr"]]) + " |")
    (out / "таблица.md").write_text("\n".join(lines))
    print(f"Готово: {out}/signals.json, таблица.csv, таблица.md — компаний {len(records)}")


if __name__ == "__main__":
    main()
