#!/usr/bin/env python3
"""gis_collect: сбор карточек компаний из публичного поиска 2ГИС (без браузера).

Пример:
  python3 gis_collect.py --search "https://2gis.ru/kazan/search/мебель на заказ" \
      --pages 2 --limit 30 --out result.csv

Берёт ссылки на фирмы со страниц поиска, разбирает SSR-HTML карточек,
сохраняет CSV: название, описание, рубрики, адрес, город, email, сайт, Telegram, VK, URL.
Уже собранные карточки пропускаются (кэш known-cards.json рядом с выдачей).
"""
import argparse
import csv
import os
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlsplit

UA = "Mozilla/5.0"
RESOLVE = {}
IFACE = ["--interface", os.environ["CURL_IFACE"]] if os.environ.get("CURL_IFACE") else []


def doh_ips(host):
    out = subprocess.run(
        ["curl", "-s", "--max-time", "10", "-H", "accept: application/dns-json",
         f"https://cloudflare-dns.com/dns-query?name={host}&type=A"],
        capture_output=True, text=True).stdout
    try:
        return [a["data"] for a in json.loads(out).get("Answer", []) if a.get("type") == 1]
    except Exception:
        return []


def probe(host):
    for ip in doh_ips(host):
        code = subprocess.run(
            ["curl", "-sL", *IFACE, "-o", "/dev/null", "-w", "%{http_code}", "--resolve", f"{host}:443:{ip}",
             "--connect-timeout", "5", "--max-time", "12", "-A", UA, f"https://{host}/"],
            capture_output=True, text=True).stdout.strip()
        if code not in ("", "000"):
            return ip
    return ""


def get(url, tries=3, timeout=10):
    parts = urlsplit(url)
    url = parts._replace(path=quote(parts.path), query=quote(parts.query, safe="=&")).geturl()
    host = parts.hostname or ""
    resolve = ["--resolve", f"{host}:443:{RESOLVE[host]}"] if host in RESOLVE else []
    for attempt in range(1, tries + 1):
        p = subprocess.run(
            ["curl", "-sL", "--compressed", *IFACE, "-A", UA, *resolve,
             "--connect-timeout", "5", "--max-time", str(timeout), url],
            capture_output=True, text=True, errors="replace")
        if len(p.stdout) > 5000:
            return p.stdout
        time.sleep(0.8 * attempt)
    return ""


def search_links(url, pages):
    city = urlsplit(url).path.split("/")[1]
    pat = re.compile(r'href="/' + re.escape(city) + r'/firm/(\d+)"')
    out = []
    for page in range(1, pages + 1):
        body = get(url.rstrip("/") if page == 1 else f"{url.rstrip('/')}/page/{page}")
        if not body:
            break
        for fid in dict.fromkeys(pat.findall(body)):
            out.append((city, fid))
    return out


def contacts(text):
    i = text.find('"contact_groups":')
    if i < 0:
        return {}
    j = text.find("[", i)
    try:
        arr, _ = json.JSONDecoder().raw_decode(text[j:])
    except Exception:
        return {}
    out = {}
    for group in arr:
        for c in group.get("contacts", []):
            t = c.get("type")
            if t not in out:
                out[t] = c.get("value") or c.get("url") or c.get("text") or ""
    return out


def parse_card(text):
    t = re.search(r'<meta property="og:title" content="([^"]+)"', text)
    name = t.group(1).split(" на карте")[0].split(",")[0].strip() if t else ""
    rub = re.search(r'"rubrics":\[(\{.*?\})\]', text)
    rubrics = re.findall(r'"name":"([^"]+)"', rub.group(1)) if rub else []
    c = contacts(text)
    site = c.get("website", "")
    if "link.2gis" in site:
        tail = re.search(r"\?(https?://.+)$", site)
        site = tail.group(1) if tail else ""
    if site and not site.startswith("http"):
        site = "http://" + site.split("/")[0]
    if site and ("@" in site or " " in site or "2gis." in site):
        site = ""
    mail = c.get("email", "")
    if "@" not in mail or "." not in mail.split("@")[-1]:
        mail = ""
    addr = re.search(r'"address_name":"([^"]{4,120})"', text)
    desc = re.search(r'"purpose_name":"([^"]{3,120})"', text)
    city = re.search(r'"city_alias":"([a-z\-]+)"', text)
    phone = c.get("phone", "")
    return {"name": name, "description": desc.group(1) if desc else "",
            "rubrics": "; ".join(dict.fromkeys(rubrics)),
            "address": addr.group(1) if addr else "",
            "city": city.group(1) if city else "",
            "email": mail, "site": site, "phone": phone,
            "telegram": c.get("telegram", ""), "vk": c.get("vkontakte", "")}


COLS = ["name", "description", "rubrics", "address", "city", "email", "site",
        "phone", "telegram", "vk", "gis_url"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", nargs="+", required=True,
                    help="URL поиска 2ГИС, напр. https://2gis.ru/kazan/search/мебель на заказ")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--pages", type=int, default=2, help="страниц поиска на запрос")
    ap.add_argument("--limit", type=int, default=30, help="новых карточек на запрос")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    if args.out.exists():
        ap.error("файл уже есть")

    ip = probe("2gis.ru")
    if not ip:
        raise SystemExit("2ГИС недоступен с этой сети")
    RESOLVE["2gis.ru"] = ip
    RESOLVE["www.2gis.ru"] = ip

    cache = args.out.with_suffix(".known.json")
    known = json.load(open(cache, encoding="utf-8")) if cache.exists() else {}
    links, seen = [], set(known)
    for s in args.search:
        got = search_links(s, args.pages)
        fresh = 0
        for c, f in got:
            u = f"https://2gis.ru/{c}/firm/{f}"
            if u not in seen and fresh < args.limit:
                seen.add(u)
                links.append((c, f))
                fresh += 1
        print(f"{s}: {len(got)} ссылок, новых {fresh}", flush=True)
    print(f"карточек в работе: {len(links)}", flush=True)

    def grab(item):
        city, fid = item
        url = f"https://2gis.ru/{city}/firm/{fid}"
        body = get(url)
        if not body:
            return None
        rec = parse_card(body)
        rec["gis_url"] = url
        return rec if rec["name"] else None

    rows, started = [], time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for i, rec in enumerate(ex.map(grab, links), 1):
            if rec:
                rows.append(rec)
            if i % 10 == 0:
                print(f"  {i}/{len(links)}, {(time.time()-started)/i:.1f} с/карточка", flush=True)

    with args.out.open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        known[r["gis_url"]] = 1
    json.dump(known, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"Сохранено {len(rows)} из {len(links)}. В кэше {len(known)}. Файл: {args.out}", flush=True)


if __name__ == "__main__":
    main()
