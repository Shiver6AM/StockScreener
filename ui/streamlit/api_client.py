"""Thin client for the StockScreener API. The UI never touches the database directly."""

import os
from typing import Any

import httpx

API_BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:8000")


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class ApiClient:
    def __init__(self, token: str | None = None, base_url: str = API_BASE_URL) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = httpx.Client(base_url=base_url, headers=headers, timeout=60)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            resp = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"Can't reach the API at {self._client.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise ApiError(resp.status_code, str(detail))
        return resp.json() if resp.content else None

    def login(self, email: str, password: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", "/auth/login", json={"email": email, "password": password}
        )
        return result

    def logout(self) -> None:
        self._request("POST", "/auth/logout")

    def me(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/auth/me")
        return result

    def health(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/health")
        return result

    def resources(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/system/resources")
        return result

    def data_status(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/system/data")
        return result

    # --- watchlists ---
    def watchlists(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/watchlists")
        return result

    def create_watchlist(self, name: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/watchlists", json={"name": name})
        return result

    def delete_watchlist(self, watchlist_id: int) -> None:
        self._request("DELETE", f"/watchlists/{watchlist_id}")

    def watchlist(self, watchlist_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/watchlists/{watchlist_id}")
        return result

    def add_to_watchlist(self, watchlist_id: int, symbol: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", f"/watchlists/{watchlist_id}/items", json={"symbol": symbol}
        )
        return result

    def remove_from_watchlist(self, watchlist_id: int, security_id: int) -> None:
        self._request("DELETE", f"/watchlists/{watchlist_id}/items/{security_id}")

    # --- securities ---
    def search(self, q: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/securities/search", params={"q": q})
        return result

    def lookup(self, q: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/securities/lookup", params={"q": q})
        return result

    def security(self, symbol: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/securities/{symbol}")
        return result

    def chart(self, symbol: str, days: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "GET", f"/securities/{symbol}/chart", params={"days": days}
        )
        return result

    def signals(self, symbol: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/securities/{symbol}/signals")
        return result

    # --- fundamentals ---
    def fundamentals(self, symbol: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/securities/{symbol}/fundamentals")
        return result

    def insiders(self, symbol: str, days: int = 365) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "GET", f"/securities/{symbol}/insiders", params={"days": days}
        )
        return result

    def earnings(self, symbol: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/securities/{symbol}/earnings")
        return result

    def upcoming_earnings(self, days: int = 30) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request(
            "GET", "/earnings/upcoming", params={"days": days}
        )
        return result

    # --- news ---
    def news(
        self, scope: str = "watchlist", days: int = 7, sentiment: str | None = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"scope": scope, "days": days}
        if sentiment:
            params["sentiment"] = sentiment
        result: list[dict[str, Any]] = self._request("GET", "/news", params=params)
        return result

    def security_news(self, symbol: str, days: int = 30) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "GET", f"/securities/{symbol}/news", params={"days": days}
        )
        return result

    def news_sources(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/news/sources")
        return result

    def add_news_source(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/news/sources", json=body)
        return result

    def update_news_source(self, source_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PATCH", f"/news/sources/{source_id}", json=body)
        return result

    def delete_news_source(self, source_id: int) -> None:
        self._request("DELETE", f"/news/sources/{source_id}")

    def news_authors(self, source_id: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", f"/news/sources/{source_id}/authors")
        return result

    def update_news_author(self, author_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PATCH", f"/news/authors/{author_id}", json=body)
        return result

    # --- social (Reddit) --------------------------------------------------------------
    def social_posts(self, days: int = 3, flagged: bool = False) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request(
            "GET", "/social/posts", params={"days": days, "flagged": flagged}
        )
        return result

    def security_social(self, symbol: str, days: int = 30) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "GET", f"/securities/{symbol}/social", params={"days": days}
        )
        return result

    def social_sources(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/social/sources")
        return result

    def add_social_source(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/social/sources", json=body)
        return result

    def update_social_source(self, source_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PATCH", f"/social/sources/{source_id}", json=body)
        return result

    def social_leaderboard(self, order: str = "best", limit: int = 50) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "GET", "/social/leaderboard", params={"order": order, "limit": limit}
        )
        return result

    def update_social_author(self, author_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PATCH", f"/social/authors/{author_id}", json=body)
        return result

    # --- alerts (Phase 7) ----------------------------------------------------------------
    def alert_settings(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/alerts/settings")
        return result

    def update_alert_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PUT", "/alerts/settings", json=body)
        return result

    def test_alert(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/alerts/test")
        return result

    def alert_kinds(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/alerts/kinds")
        return result

    def alert_rules(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/alerts/rules")
        return result

    def create_alert_rule(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/alerts/rules", json=body)
        return result

    def update_alert_rule(self, rule_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PUT", f"/alerts/rules/{rule_id}", json=body)
        return result

    def delete_alert_rule(self, rule_id: int) -> None:
        self._request("DELETE", f"/alerts/rules/{rule_id}")

    def alert_history(self, limit: int = 100) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request(
            "GET", "/alerts/history", params={"limit": limit}
        )
        return result

    def run_alerts(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/alerts/run")
        return result

    def clear_alerts(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/alerts/clear")
        return result

    def alert_briefing(self, profile_id: int | None = None) -> dict[str, Any]:
        params = {"profile_id": profile_id} if profile_id else {}
        result: dict[str, Any] = self._request("GET", "/alerts/briefing", params=params)
        return result

    # --- Autopilot (ADR 0016) -----------------------------------------------------------
    def autopilot(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/autopilot")
        return result

    def update_autopilot(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PUT", "/autopilot/settings", json=body)
        return result

    def autopilot_export(self) -> str:
        """The review export as JSON text (kept as is, for download)."""
        try:
            resp = self._client.get("/autopilot/export", timeout=300)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"Can't reach the API at {self._client.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            raise ApiError(resp.status_code, resp.text)
        return resp.text

    def run_autopilot(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/autopilot/run")
        return result

    # --- paper trading (Phase 7) --------------------------------------------------------
    def paper_accounts(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/paper/accounts")
        return result

    def create_paper_account(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/paper/accounts", json=body)
        return result

    def paper_account(self, account_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/paper/accounts/{account_id}")
        return result

    def update_paper_account(self, account_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PATCH", f"/paper/accounts/{account_id}", json=body)
        return result

    def delete_paper_account(self, account_id: int) -> None:
        self._request("DELETE", f"/paper/accounts/{account_id}")

    def run_paper_account(self, account_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", f"/paper/accounts/{account_id}/run")
        return result

    def paper_orders(self, account_id: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", f"/paper/accounts/{account_id}/orders")
        return result

    def place_paper_order(self, account_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", f"/paper/accounts/{account_id}/orders", json=body
        )
        return result

    def cancel_paper_order(self, order_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("DELETE", f"/paper/orders/{order_id}")
        return result

    def paper_performance(self, account_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/paper/accounts/{account_id}/performance")
        return result

    def paper_strategy_defaults(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/paper/strategy-defaults")
        return result

    def journal(self, account_id: int | None = None) -> list[dict[str, Any]]:
        params = {"account_id": account_id} if account_id else {}
        result: list[dict[str, Any]] = self._request("GET", "/paper/journal", params=params)
        return result

    def add_journal(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/paper/journal", json=body)
        return result

    def update_journal(self, entry_id: int, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("PATCH", f"/paper/journal/{entry_id}", json=body)
        return result

    def delete_journal(self, entry_id: int) -> None:
        self._request("DELETE", f"/paper/journal/{entry_id}")

    # --- scoring models ------------------------------------------------------------------
    def models(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/models")
        return result

    def model_catalog(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/models/catalog")
        return result

    def create_model(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/models", json=body)
        return result

    def archive_model(self, profile_id: int) -> None:
        self._request("DELETE", f"/models/{profile_id}")

    def model_versions(self, profile_id: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", f"/models/{profile_id}/versions")
        return result

    def save_model_version(
        self, profile_id: int, config: dict[str, Any], note: str | None
    ) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", f"/models/{profile_id}/versions", json={"config": config, "note": note}
        )
        return result

    def rollback_model(self, profile_id: int, version_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", f"/models/{profile_id}/rollback", json={"version_id": version_id}
        )
        return result

    def compare_versions(self, a: int, b: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/models/compare", params={"a": a, "b": b})
        return result

    def preview_model(
        self, config: dict[str, Any], compare_profile_id: int | None = None
    ) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST",
            "/models/preview",
            json={"config": config, "compare_profile_id": compare_profile_id},
        )
        return result

    # --- scores ------------------------------------------------------------------------
    def score(self, symbol: str, profile_id: int | None = None) -> dict[str, Any]:
        params = {"profile_id": profile_id} if profile_id else {}
        result: dict[str, Any] = self._request("GET", f"/securities/{symbol}/score", params=params)
        return result

    def score_history(
        self, symbol: str, profile_id: int | None = None, days: int = 365
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"days": days}
        if profile_id:
            params["profile_id"] = profile_id
        result: dict[str, Any] = self._request(
            "GET", f"/securities/{symbol}/score-history", params=params
        )
        return result

    def watchlist_scores(self, watchlist_id: int, profile_id: int | None = None) -> dict[str, Any]:
        params = {"profile_id": profile_id} if profile_id else {}
        result: dict[str, Any] = self._request(
            "GET", f"/scores/watchlist/{watchlist_id}", params=params
        )
        return result

    def screener(self, **params: Any) -> dict[str, Any]:
        clean = {k: v for k, v in params.items() if v not in (None, "", [])}
        result: dict[str, Any] = self._request("GET", "/screener", params=clean)
        return result

    # --- backtests ---------------------------------------------------------------------
    def backtest_options(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/backtests/options")
        return result

    def create_backtest(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/backtests", json=body)
        return result

    def backtests(self, mode: str | None = None) -> list[dict[str, Any]]:
        params = {"mode": mode} if mode else {}
        result: list[dict[str, Any]] = self._request("GET", "/backtests", params=params)
        return result

    def backtest(self, run_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/backtests/{run_id}")
        return result

    def delete_backtest(self, run_id: int) -> None:
        self._request("DELETE", f"/backtests/{run_id}")

    def research_options(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/research/options")
        return result

    def create_research(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/research", json=body)
        return result

    def research_runs(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/research")
        return result

    def research_run(self, run_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/research/{run_id}")
        return result

    def save_research_suggestion(self, run_id: int, note: str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", f"/research/{run_id}/save-suggestion", json={"note": note}
        )
        return result

    def delete_research(self, run_id: int) -> None:
        self._request("DELETE", f"/research/{run_id}")

    def optimizer_options(self) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/optimizer/options")
        return result

    def create_optimizer(self, body: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("POST", "/optimizer", json=body)
        return result

    def optimizer_runs(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._request("GET", "/optimizer")
        return result

    def optimizer_run(self, run_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", f"/optimizer/{run_id}")
        return result

    def save_optimizer_suggestion(self, run_id: int, note: str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = self._request(
            "POST", f"/optimizer/{run_id}/save-suggestion", json={"note": note}
        )
        return result

    def delete_optimizer(self, run_id: int) -> None:
        self._request("DELETE", f"/optimizer/{run_id}")

    def compare_backtests(self, ids: list[int]) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", "/backtests/compare", params={"ids": ids})
        return result
