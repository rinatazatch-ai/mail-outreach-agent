---
name: hh-signals
description: >-
  Find demand signals on HeadHunter (hh.ru) for cold outreach — collects companies with fresh vacancies that indicate buying intent, crawls their public websites for published emails and phones, checks MX, and outputs a table «company · description · vacancy · search query · why it is a signal · email · phone · contact person · status». Use whenever the user asks to find leads, prospects or signals on HH, «find companies hiring …», «find demand signals», «build a prospect list from vacancies». Not for sending emails — this skill only finds and documents signals.
---

# HH Signals — demand signals from HeadHunter

The product of this skill is a **signal table**: which company, which vacancy, which query
found it, why it is a reason to reach out, published contacts and status. Feed it into your
outreach workflow afterwards — this skill never sends anything.

## Step 0. Define what a signal is

Ask the user (one short question if missing):

- **Which vacancies count as a signal** for your product (roles, keywords);
- **Who to exclude** (competitors, irrelevant industries);
- Regions and freshness window (default 14 days), target company count.

## Step 1. Collect with the script

```bash
python3 scripts/hh_signals.py \
  --text "<query 1>" --text "<query 2>" \
  --days 14 --limit 30 \
  --out "hh-signals_$(date +%Y-%m-%d)"
```

Requires the `hh` CLI (or any command compatible with `hh get "/vacancies?..."`) configured
with HH API credentials — see README. Override the command via `HH_CMD`, network interface
via `CURL_IFACE` (e.g. `en0` on macOS behind specific routing).

The script: searches vacancies → groups by employer → fetches employer cards (description,
industry, site) → crawls public websites (homepage + contacts pages) → collects published
emails/phones → MX-checks the first email domain.

Output: `signals.json`, `таблица.csv`, `таблица.md`. Quick run without contacts: `--no-crawl`.

If HH returns 401/403, tell the user the token needs reissuing — do not work around it silently.

## Step 2. Filter and deduplicate

Remove competitors and irrelevant companies **with a stated reason**. Check each company
against the user's existing lead base / CRM / stop-list if provided, and mark the status:
«new» / «already in base» / «previously contacted» / «stop-list». Never drop silently.

## Step 3. Contact person and data honesty

- **Contact person (ЛПР)** — only if a person and role are publicly confirmed (company site,
  public profile). Otherwise write «не найден». Never guess by job title, never invent
  addresses from domain patterns.
- **Email** — published addresses only. Phrase: «published on site, MX present»;
  the existence of a specific mailbox is not confirmed.
- A vacancy is not proof of demand from a specific person and not a ready recipient.
  Empty cells are better than invented ones.

## Step 4. Deliver

Show the table and a summary: vacancies found, companies, new ones, ones without contacts.
If signals are scarce or the source is exhausted for this niche, say so plainly and suggest
alternative sources (business directories, maps, catalogs) instead of padding the list.

## Token economy

Collection is script-only — no screenshots, no manual crawling. The agent tunes queries,
reads the final table and makes filtering decisions.
