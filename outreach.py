"""Lightweight recruiter research & personalized cold-email outreach (zero extra deps).

Safety & anti-spam design:
- Only parses publicly accessible web pages (never logins, CAPTCHAs, or private APIs).
- Filters out noreply/system/asset false positives and deduplicates against outreach_leads.csv.
- Always saves drafts first and requires explicit user confirmation (confirmed=True)
  before sending via Gmail SMTP SSL (GMAIL_ADDRESS + GMAIL_APP_PASSWORD in .env).
- Enforces a per-batch cap (max 25 per confirmed batch) + polite delay so the user's
  Gmail account isn't flagged or suspended for bulk spam.
"""

from __future__ import annotations

import csv
import html
import os
import re
import smtplib
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
LEADS_CSV = BASE_DIR / "outreach_leads.csv"
DRAFTS_CSV = BASE_DIR / "outreach_drafts.csv"

_MAX_BATCH_CAP = 25
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

_IGNORED_PREFIXES = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "privacy",
    "legal",
    "abuse",
    "postmaster",
    "webmaster",
    "hostmaster",
    "mailer-daemon",
    "security",
    "billing",
    "support",
    "press",
    "media",
    "example",
    "ombuds",
    "ethics",
    "grievance",
    "compliance",
    "whistle",
    "investor",
    "accessibility",
    "feedback",
    "info",
)

_IGNORED_DOMAINS = (
    "example.com",
    "example.org",
    "sentry.io",
    "wixpress.com",
    "cloudflare.com",
    "googleapis.com",
    "gstatic.com",
    "w3.org",
    "schema.org",
    "github.com",
    "duckduckgo.com",
)

_IGNORED_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".ico")

_HIRING_HINTS = ("hr", "career", "careers", "job", "jobs", "recruit", "talent", "hiring", "people")


def _clean_email(raw: str) -> str | None:
    em = raw.strip().lower().strip(".,;:<>()[]\"'")
    if "@" not in em or len(em) > 100:
        return None
    if any(em.endswith(ext) for ext in _IGNORED_EXTS):
        return None
    local, dom = em.split("@", 1)
    if not local or "." not in dom:
        return None
    if any(dom == bad or dom.endswith("." + bad) for bad in _IGNORED_DOMAINS):
        return None
    if any(local == p or local.startswith(p + ".") or local.startswith(p + "-") for p in _IGNORED_PREFIXES):
        return None
    return em


def _extract_emails_from_text(text: str) -> list[str]:
    unescaped = html.unescape(text or "")
    seen: set[str] = set()
    hiring: list[str] = []
    other: list[str] = []
    for match in _EMAIL_RE.findall(unescaped):
        cleaned = _clean_email(match)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        local = cleaned.split("@", 1)[0]
        if any(h in local for h in _HIRING_HINTS):
            hiring.append(cleaned)
        else:
            other.append(cleaned)
    return hiring + other


def _company_from_email(email: str) -> str:
    dom = email.split("@", 1)[1].lower()
    stem = dom.split(".", 1)[0]
    if stem in {"gmail", "yahoo", "outlook", "hotmail", "protonmail", "icloud"}:
        return "your team"
    return stem.replace("-", " ").replace("_", " ").title()


def _fetch_url_text(url: str, timeout: int = 8) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/" not in ctype and "json" not in ctype and "xml" not in ctype and ctype:
            return ""
        raw = resp.read(250_000)
    return raw.decode("utf-8", errors="ignore")


def _search_public_urls(query: str, max_urls: int = 12) -> list[str]:
    """Search DuckDuckGo HTML endpoint for public career/contact URLs."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://html.duckduckgo.com/html/?q={encoded}"
    try:
        body = _fetch_url_text(url, timeout=10)
    except Exception:
        return []
    links: list[str] = []
    seen: set[str] = set()
    # Extract uddg= redirected target URLs
    for m in re.findall(r'uddg=([^"&]+)', body):
        decoded = urllib.parse.unquote(m)
        if not decoded.startswith(("http://", "https://")):
            continue
        host = (urllib.parse.urlparse(decoded).hostname or "").lower()
        if any(skip in host for skip in ("linkedin.com", "facebook.com", "instagram.com", "twitter.com", "youtube.com")):
            continue
        if decoded not in seen:
            seen.add(decoded)
            links.append(decoded)
        if len(links) >= max_urls:
            break
    return links


def _load_leads() -> list[dict[str, str]]:
    if not LEADS_CSV.exists():
        return []
    with LEADS_CSV.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _save_leads(rows: list[dict[str, str]]) -> None:
    fields = ["email", "company", "domain", "source_url", "status", "sent_at"]
    with LEADS_CSV.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in fields})


def find_recruiter_emails(
    domain_query: str,
    *,
    urls: list[str] | None = None,
    max_results: int = 25,
) -> dict[str, Any]:
    """Find publicly listed hiring/recruiter email addresses and store deduplicated leads."""
    dq = (domain_query or "").strip()
    if not dq and not urls:
        return {"status": "error", "error": "Provide domain_query or urls."}
    cap = max(1, min(100, int(max_results)))

    target_urls: list[str] = [u.strip() for u in (urls or []) if u.strip().startswith(("http://", "https://"))]
    if not target_urls:
        search_q = f"{dq} careers HR recruiter email"
        target_urls = _search_public_urls(search_q, max_urls=15)

    if not target_urls:
        return {
            "status": "no_results",
            "query": dq,
            "message": "No public pages returned. You can also pass explicit company career URLs.",
        }

    existing_rows = _load_leads()
    existing_emails = {r.get("email", "").lower() for r in existing_rows}
    added: list[dict[str, str]] = []

    for u in target_urls:
        if len(added) >= cap:
            break
        try:
            page = _fetch_url_text(u, timeout=7)
        except Exception:
            continue
        for em in _extract_emails_from_text(page):
            if em in existing_emails:
                continue
            existing_emails.add(em)
            row = {
                "email": em,
                "company": _company_from_email(em),
                "domain": dq,
                "source_url": u,
                "status": "new",
                "sent_at": "",
            }
            existing_rows.append(row)
            added.append(row)
            if len(added) >= cap:
                break

    if added:
        _save_leads(existing_rows)

    return {
        "status": "ok",
        "query": dq,
        "pages_scanned": len(target_urls),
        "new_leads_found": len(added),
        "total_leads": len(existing_rows),
        "leads_file": str(LEADS_CSV),
        "sample": [f"{r['email']} ({r['company']})" for r in added[:10]],
    }


def draft_cold_emails(
    subject_template: str,
    body_template: str,
    *,
    role: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Generate personalized email drafts into outreach_drafts.csv from unsent leads."""
    subj_t = (subject_template or "").strip()
    body_t = (body_template or "").strip()
    if not subj_t or not body_t:
        return {"status": "error", "error": "Both subject_template and body_template are required."}

    leads = _load_leads()
    pending = [r for r in leads if r.get("status", "new") in {"new", "drafted"}][: max(1, min(_MAX_BATCH_CAP, int(limit)))]
    if not pending:
        return {"status": "no_leads", "message": "No unsent leads in outreach_leads.csv. Run find_recruiter_emails first."}

    drafts: list[dict[str, str]] = []
    for r in pending:
        ctx = {
            "company": r.get("company") or "your team",
            "domain": r.get("domain") or role or "this domain",
            "role": role or r.get("domain") or "this role",
        }
        try:
            subj = subj_t.format(**ctx)
            body = body_t.format(**ctx)
        except Exception:
            subj = subj_t
            body = body_t
        drafts.append(
            {
                "email": r["email"],
                "company": ctx["company"],
                "subject": subj,
                "body": body,
            }
        )
        r["status"] = "drafted"

    _save_leads(leads)
    with DRAFTS_CSV.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["email", "company", "subject", "body"])
        writer.writeheader()
        writer.writerows(drafts)

    return {
        "status": "ok",
        "draft_count": len(drafts),
        "drafts_file": str(DRAFTS_CSV),
        "preview_subject": drafts[0]["subject"],
        "preview_body": drafts[0]["body"][:400],
        "recipients": [d["email"] for d in drafts[:10]],
        "next_step": "Review the drafts and ask the user for explicit confirmation before calling send_outreach_batch(confirmed=true).",
    }


def send_outreach_batch(
    *,
    confirmed: bool = False,
    max_send: int = 20,
    delay_sec: float = 4.0,
    resume_path: str = "",
) -> dict[str, Any]:
    """Send drafted cold emails via Gmail SMTP SSL (requires explicit confirmation & batch cap)."""
    if not DRAFTS_CSV.exists():
        return {"status": "error", "error": "No outreach_drafts.csv found. Call draft_cold_emails first."}

    with DRAFTS_CSV.open("r", encoding="utf-8", newline="") as f:
        drafts = list(csv.DictReader(f))
    if not drafts:
        return {"status": "error", "error": "Drafts file is empty."}

    cap = max(1, min(_MAX_BATCH_CAP, int(max_send)))
    batch = drafts[:cap]

    if not confirmed:
        return {
            "status": "needs_confirmation",
            "count": len(batch),
            "batch_cap": _MAX_BATCH_CAP,
            "preview_subject": batch[0].get("subject", ""),
            "recipients": [d.get("email", "") for d in batch[:10]],
            "message": (
                f"Ready to send {len(batch)} personalized email(s) (capped at {_MAX_BATCH_CAP}/batch to protect Gmail reputation). "
                "Ask the user for explicit confirmation before re-calling with confirmed=true."
            ),
        }

    sender = os.getenv("GMAIL_ADDRESS", "").strip()
    app_pw = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not sender or not app_pw:
        return {
            "status": "missing_credentials",
            "message": "Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD (Gmail 16-char App Password) in .env first.",
        }

    att_bytes: bytes | None = None
    att_name = ""
    if resume_path:
        rp = Path(resume_path).expanduser()
        if not rp.is_file():
            return {"status": "error", "error": f"Resume file not found: {rp}"}
        att_bytes = rp.read_bytes()
        att_name = rp.name

    leads = _load_leads()
    lead_by_email = {r.get("email", "").lower(): r for r in leads}
    sent = 0
    errors: list[str] = []
    safe_delay = max(2.0, min(15.0, float(delay_sec)))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
            smtp.login(sender, app_pw)
            for idx, d in enumerate(batch):
                to_addr = (d.get("email") or "").strip().lower()
                if not to_addr:
                    continue
                if lead_by_email.get(to_addr, {}).get("status") == "sent":
                    continue
                msg = EmailMessage()
                msg["From"] = sender
                msg["To"] = to_addr
                msg["Subject"] = d.get("subject", "")
                msg.set_content(d.get("body", ""))
                if att_bytes and att_name:
                    msg.add_attachment(att_bytes, maintype="application", subtype="pdf", filename=att_name)
                try:
                    smtp.send_message(msg)
                    sent += 1
                    if to_addr in lead_by_email:
                        lead_by_email[to_addr]["status"] = "sent"
                        lead_by_email[to_addr]["sent_at"] = time.strftime("%Y-%m-%d %H:%M")
                except Exception as exc:
                    errors.append(f"{to_addr}: {type(exc).__name__}: {exc}")
                if idx < len(batch) - 1:
                    time.sleep(safe_delay)
    except Exception as exc:
        _save_leads(leads)
        return {"status": "error", "sent": sent, "error": f"{type(exc).__name__}: {exc}"}

    _save_leads(leads)
    return {
        "status": "ok",
        "sent": sent,
        "failed": len(errors),
        "errors": errors[:5],
        "leads_file": str(LEADS_CSV),
    }
