"""SEC EDGAR: company tickers, filing lists, XBRL company facts and Form 4 documents.

The SEC asks automated clients to identify themselves with a contact in the User-Agent
(settings.sec_user_agent) and to stay under 10 requests/second.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from stockscreener.config import get_settings
from stockscreener.providers.base import ProviderError, RateLimiter, with_retries

TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

EASTERN = ZoneInfo("America/New_York")


class SecNotConfiguredError(ProviderError):
    """SEC_USER_AGENT isn't set."""


@dataclass(frozen=True)
class SecCompany:
    cik: str  # zero-padded to 10 digits
    name: str
    ticker: str
    exchange: str | None


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str
    filing_date: date
    accepted_at: datetime | None
    report_date: date | None
    items: str | None
    primary_document: str | None


def pad_cik(cik: int | str) -> str:
    return str(int(cik)).zfill(10)


def parse_tickers(payload: dict[str, Any]) -> list[SecCompany]:
    try:
        fields = payload["fields"]
        rows = payload["data"]
    except (KeyError, TypeError) as exc:
        raise ProviderError("Unexpected SEC tickers response") from exc
    idx = {f: i for i, f in enumerate(fields)}
    out = []
    for r in rows:
        out.append(
            SecCompany(
                cik=pad_cik(r[idx["cik"]]),
                name=str(r[idx["name"]]),
                ticker=str(r[idx["ticker"]]).upper(),
                exchange=r[idx["exchange"]] if "exchange" in idx else None,
            )
        )
    return out


def accepted_time(text: str | None) -> datetime | None:
    """EDGAR acceptance timestamps. Treated as US Eastern wall-clock time (the conservative
    reading: if they were really UTC, this only makes data available later, never earlier)."""
    if not text:
        return None
    try:
        naive = datetime.fromisoformat(text.replace("Z", "").split(".")[0])
    except ValueError:
        return None
    return naive.replace(tzinfo=EASTERN).astimezone(UTC)


def fallback_available_at(filed: date) -> datetime:
    """When only the filing date is known: end of that day, Eastern (conservative)."""
    return datetime.combine(filed, time(23, 59), tzinfo=EASTERN).astimezone(UTC)


def parse_filings(payload: dict[str, Any]) -> list[Filing]:
    recent = (payload.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    out = []
    for i, form in enumerate(forms):

        def col(name: str, i: int = i) -> Any:
            values = recent.get(name) or []
            return values[i] if i < len(values) else None

        report = col("reportDate")
        out.append(
            Filing(
                accession=str(col("accessionNumber")),
                form=str(form),
                filing_date=date.fromisoformat(col("filingDate")),
                accepted_at=accepted_time(col("acceptanceDateTime")),
                report_date=date.fromisoformat(report) if report else None,
                items=col("items") or None,
                primary_document=col("primaryDocument") or None,
            )
        )
    return out


def form4_xml_document(primary_document: str) -> str:
    """Submissions list the rendered Form 4 (e.g. 'xslF345X05/doc.xml'); the raw XML is the
    same file name without the stylesheet folder."""
    return re.sub(r"^xslF345X\d+/", "", primary_document)


class SecClient:
    name = "sec"

    def __init__(self, user_agent: str | None = None) -> None:
        settings = get_settings()
        self.user_agent = (
            user_agent if user_agent is not None else settings.sec_user_agent
        ).strip()
        self._limiter = RateLimiter(1.0 / settings.sec_requests_per_second)
        self.requests = 0
        self.errors = 0

    @property
    def configured(self) -> bool:
        return bool(self.user_agent)

    async def _get(self, url: str) -> httpx.Response:
        if not self.configured:
            raise SecNotConfiguredError("Set SEC_USER_AGENT to enable SEC data.")

        async def call() -> httpx.Response:
            await self._limiter.wait()
            self.requests += 1
            async with httpx.AsyncClient(
                timeout=60, headers={"User-Agent": self.user_agent}, follow_redirects=True
            ) as c:
                r = await c.get(url)
            if r.status_code == 404:
                return r
            r.raise_for_status()
            return r

        try:
            return await with_retries(call, what=f"SEC {url.split('/')[-1]}")
        except ProviderError:
            self.errors += 1
            raise

    async def _json(self, url: str) -> dict[str, Any] | None:
        r = await self._get(url)
        if r.status_code == 404:
            return None
        data: dict[str, Any] = r.json()
        return data

    async def companies(self) -> list[SecCompany]:
        data = await self._json(TICKERS_URL)
        if data is None:
            raise ProviderError("SEC ticker list not found")
        return parse_tickers(data)

    async def submissions(self, cik: str) -> dict[str, Any] | None:
        return await self._json(SUBMISSIONS_URL.format(cik=pad_cik(cik)))

    async def company_facts(self, cik: str) -> dict[str, Any] | None:
        return await self._json(FACTS_URL.format(cik=pad_cik(cik)))

    async def form4(self, cik: str, filing: Filing) -> str | None:
        if not filing.primary_document:
            return None
        url = ARCHIVE_URL.format(
            cik=int(cik),
            acc=filing.accession.replace("-", ""),
            doc=form4_xml_document(filing.primary_document),
        )
        r = await self._get(url)
        return None if r.status_code == 404 else r.text
