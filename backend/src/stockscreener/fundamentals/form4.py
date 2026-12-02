"""Parse SEC Form 4 (insider transaction) XML documents."""

from dataclasses import dataclass
from datetime import date
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET  # guards against malicious XML


@dataclass(frozen=True)
class InsiderTrade:
    line_no: int
    insider_name: str
    insider_cik: str | None
    role: str
    is_director: bool
    is_officer: bool
    is_ten_pct_owner: bool
    transaction_date: date
    code: str
    acquired: bool
    shares: float
    price: float | None
    shares_after: float | None
    direct: bool
    planned_10b5_1: bool


def _text(el: Element | None, path: str) -> str | None:
    if el is None:
        return None
    node = el.find(path)
    if node is None or node.text is None:
        return None
    t = node.text.strip()
    return t or None


def _flag(el: Element | None, path: str) -> bool:
    v = (_text(el, path) or "").lower()
    return v in ("1", "true")


def _num(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def parse_form4(xml_text: str) -> tuple[str | None, str | None, list[InsiderTrade]]:
    """Returns (issuer CIK, issuer trading symbol, non-derivative transactions)."""
    root = SafeET.fromstring(xml_text.encode())
    issuer_cik = _text(root, "issuer/issuerCik")
    symbol = _text(root, "issuer/issuerTradingSymbol")
    owner = root.find("reportingOwner")
    name = _text(owner, "reportingOwnerId/rptOwnerName") or "Unknown"
    cik = _text(owner, "reportingOwnerId/rptOwnerCik")
    rel = owner.find("reportingOwnerRelationship") if owner is not None else None
    is_dir = _flag(rel, "isDirector")
    is_off = _flag(rel, "isOfficer")
    is_ten = _flag(rel, "isTenPercentOwner")
    roles = []
    if is_off:
        roles.append(_text(rel, "officerTitle") or "Officer")
    if is_dir:
        roles.append("Director")
    if is_ten:
        roles.append("10% owner")
    if not roles:
        roles.append(_text(rel, "otherText") or "Other")
    planned = _flag(root, "aff10b5One")

    trades: list[InsiderTrade] = []
    table = root.find("nonDerivativeTable")
    if table is None:
        return issuer_cik, symbol, trades
    for i, tx in enumerate(table.findall("nonDerivativeTransaction"), start=1):
        when = _text(tx, "transactionDate/value")
        code = _text(tx, "transactionCoding/transactionCode")
        shares = _num(_text(tx, "transactionAmounts/transactionShares/value"))
        ad = _text(tx, "transactionAmounts/transactionAcquiredDisposedCode/value")
        if not (when and code and shares is not None and ad):
            continue
        try:
            tx_date = date.fromisoformat(when[:10])
        except ValueError:
            continue
        # A per-transaction footnote can also mark a 10b5-1 plan; the document flag covers
        # filings since 2023.
        trades.append(
            InsiderTrade(
                line_no=i,
                insider_name=name[:200],
                insider_cik=cik,
                role=", ".join(roles)[:200],
                is_director=is_dir,
                is_officer=is_off,
                is_ten_pct_owner=is_ten,
                transaction_date=tx_date,
                code=code[:2],
                acquired=ad.upper() == "A",
                shares=shares,
                price=_num(_text(tx, "transactionAmounts/transactionPricePerShare/value")),
                shares_after=_num(
                    _text(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")
                ),
                direct=(_text(tx, "ownershipNature/directOrIndirectOwnership/value") or "D") == "D",
                planned_10b5_1=planned,
            )
        )
    return issuer_cik, symbol, trades
