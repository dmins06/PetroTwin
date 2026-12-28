"""Tax Data Collector and official government document HTML parser."""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

import requests
try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover - optional collectors extra not required for API serving
    BeautifulSoup = None  # type: ignore[assignment]

logger = logging.getLogger("petrotwin.taxes.collector")

DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_RETRY_COUNT = 2
DEFAULT_RETRY_DELAY_SECONDS = 2.0


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_vn_date(raw: str | None) -> str | None:
    if not raw:
        return None
    m = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", raw.strip())
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return f"{year:04d}-{month:02d}-{day:02d}"
    except ValueError:
        return None


def parse_vanban_html(html: str, source_url: str) -> dict[str, Any]:
    """Parse metadata and PDF attachment links from a vanban.chinhphu.vn page."""
    if not isinstance(html, str) or not html.strip():
        raise ValueError(f"Empty HTML response from {source_url}")

    soup = BeautifulSoup(html, "html.parser")
    text = " ".join(soup.stripped_strings)

    m_so = re.search(r"Số ký hiệu\s*[:\s]*([^\s]+)", text)
    m_bh = re.search(r"Ngày ban hành\s*[:\s]*(\d{1,2}[/-]\d{1,2}[/-]\d{4})", text)
    m_hl = re.search(r"Ngày có hiệu lực\s*[:\s]*(\d{1,2}[/-]\d{1,2}[/-]\d{4})", text)
    m_tt = re.search(r"Trích yếu\s*[:\s]*(.+?)(?:Tài liệu đính kèm|Các văn bản khác|$)", text)

    pdf_links: list[str] = []
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if ".pdf" in href.lower():
            if href.startswith("/"):
                href = "https://vanban.chinhphu.vn" + href
            if href not in pdf_links:
                pdf_links.append(href)

    return {
        "source_url": source_url,
        "document_number": m_so.group(1).strip() if m_so else None,
        "issued_date": _parse_vn_date(m_bh.group(1)) if m_bh else None,
        "effective_from": _parse_vn_date(m_hl.group(1)) if m_hl else None,
        "summary": m_tt.group(1).strip()[:300] if m_tt else None,
        "attachment_urls": pdf_links,
        "retrieved_at": _utcnow_iso(),
    }


def fetch_document_metadata(
    source_url: str,
    *,
    session: requests.Session | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    retries: int = DEFAULT_RETRY_COUNT,
    retry_delay: float = DEFAULT_RETRY_DELAY_SECONDS,
) -> dict[str, Any]:
    """Fetch and parse official government document metadata with bounded retries."""
    s = session or requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; PetroTwin-TaxCollector/1.0)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "vi,en;q=0.9",
    }
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = s.get(source_url, headers=headers, timeout=timeout, verify=True)
            if 400 <= resp.status_code < 500:
                resp.raise_for_status()
            if resp.status_code >= 500:
                resp.raise_for_status()
            resp.encoding = resp.encoding or "utf-8"
            parsed = parse_vanban_html(resp.text, source_url)
            logger.info(
                json.dumps(
                    {
                        "event": "tax_doc_fetched",
                        "source_url": source_url,
                        "document_number": parsed.get("document_number"),
                        "attachments": len(parsed.get("attachment_urls") or []),
                    },
                    ensure_ascii=False,
                )
            )
            return parsed
        except requests.HTTPError as exc:
            last_exc = exc
            if exc.response is not None and 400 <= exc.response.status_code < 500:
                raise
            if attempt < retries:
                time.sleep(retry_delay)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(retry_delay)
    assert last_exc is not None
    raise last_exc
