"""Which XBRL concepts feed each metric, in priority order.

US filers use the us-gaap taxonomy; many Canadian SEC filers (40-F) use ifrs-full.
Companies change concepts over time (e.g. SalesRevenueNet -> RevenueFromContract...), so
each period takes its value from the highest-priority concept that reports it.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricDef:
    key: str
    label: str
    kind: str  # "duration" (income/cash-flow) or "instant" (balance sheet)
    unit_kind: str  # "money" | "per_share" | "shares"
    concepts: tuple[str, ...]  # "taxonomy:Concept"


METRICS: dict[str, MetricDef] = {
    m.key: m
    for m in [
        MetricDef(
            "revenue",
            "Revenue",
            "duration",
            "money",
            (
                "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
                "us-gaap:Revenues",
                "us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax",
                "us-gaap:SalesRevenueNet",
                "us-gaap:RevenuesNetOfInterestExpense",
                "ifrs-full:Revenue",
                "ifrs-full:RevenueFromContractsWithCustomers",
            ),
        ),
        MetricDef(
            "gross_profit",
            "Gross profit",
            "duration",
            "money",
            ("us-gaap:GrossProfit", "ifrs-full:GrossProfit"),
        ),
        MetricDef(
            "operating_income",
            "Operating income",
            "duration",
            "money",
            ("us-gaap:OperatingIncomeLoss", "ifrs-full:ProfitLossFromOperatingActivities"),
        ),
        MetricDef(
            "net_income",
            "Net income",
            "duration",
            "money",
            (
                "us-gaap:NetIncomeLoss",
                "us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic",
                "us-gaap:ProfitLoss",
                "ifrs-full:ProfitLossAttributableToOwnersOfParent",
                "ifrs-full:ProfitLoss",
            ),
        ),
        MetricDef(
            "eps_diluted",
            "EPS (diluted)",
            "duration",
            "per_share",
            (
                "us-gaap:EarningsPerShareDiluted",
                "us-gaap:EarningsPerShareBasicAndDiluted",
                "ifrs-full:DilutedEarningsLossPerShare",
            ),
        ),
        MetricDef(
            "operating_cash_flow",
            "Operating cash flow",
            "duration",
            "money",
            (
                "us-gaap:NetCashProvidedByUsedInOperatingActivities",
                "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                "ifrs-full:CashFlowsFromUsedInOperatingActivities",
            ),
        ),
        MetricDef(
            "capex",
            "Capital expenditures",
            "duration",
            "money",
            (
                "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
                "us-gaap:PaymentsToAcquireProductiveAssets",
                "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
                "ifrs-full:PurchaseOfPropertyPlantAndEquipment",
            ),
        ),
        MetricDef(
            "depreciation",
            "Depreciation & amortization",
            "duration",
            "money",
            (
                "us-gaap:DepreciationDepletionAndAmortization",
                "us-gaap:DepreciationAndAmortization",
                "us-gaap:DepreciationAmortizationAndAccretionNet",
                "ifrs-full:DepreciationAndAmortisationExpense",
            ),
        ),
        MetricDef(
            "diluted_shares",
            "Diluted shares (weighted)",
            "duration",
            "shares",
            (
                "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",
                "ifrs-full:AdjustedWeightedAverageShares",
                "ifrs-full:WeightedAverageShares",
            ),
        ),
        MetricDef(
            "total_assets",
            "Total assets",
            "instant",
            "money",
            ("us-gaap:Assets", "ifrs-full:Assets"),
        ),
        MetricDef(
            "total_liabilities",
            "Total liabilities",
            "instant",
            "money",
            ("us-gaap:Liabilities", "ifrs-full:Liabilities"),
        ),
        MetricDef(
            "equity",
            "Shareholders' equity",
            "instant",
            "money",
            (
                "us-gaap:StockholdersEquity",
                "us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
                "ifrs-full:EquityAttributableToOwnersOfParent",
                "ifrs-full:Equity",
            ),
        ),
        MetricDef(
            "cash",
            "Cash & equivalents",
            "instant",
            "money",
            (
                "us-gaap:CashAndCashEquivalentsAtCarryingValue",
                "us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                "ifrs-full:CashAndCashEquivalents",
            ),
        ),
        MetricDef(
            "long_term_debt",
            "Long-term debt",
            "instant",
            "money",
            (
                "us-gaap:LongTermDebtNoncurrent",
                "us-gaap:LongTermDebt",
                "us-gaap:LongTermDebtAndCapitalLeaseObligations",
                "ifrs-full:NoncurrentFinancialLiabilities",
            ),
        ),
        MetricDef(
            "short_term_debt",
            "Short-term debt",
            "instant",
            "money",
            (
                "us-gaap:LongTermDebtCurrent",
                "us-gaap:DebtCurrent",
                "us-gaap:ShortTermBorrowings",
                "ifrs-full:CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings",
            ),
        ),
        MetricDef(
            "shares_outstanding",
            "Shares outstanding (cover)",
            "instant",
            "shares",
            ("dei:EntityCommonStockSharesOutstanding",),
        ),
    ]
}

PERIODIC_FORMS = {
    "10-Q",
    "10-K",
    "10-Q/A",
    "10-K/A",
    "40-F",
    "40-F/A",
    "20-F",
    "20-F/A",
    "10-KT",
    "10-QT",
    "6-K",
}
FINANCIAL_REPORT_FORMS = {
    "10-Q",
    "10-K",
    "10-Q/A",
    "10-K/A",
    "40-F",
    "40-F/A",
    "20-F",
    "20-F/A",
    "10-KT",
    "10-QT",
}
