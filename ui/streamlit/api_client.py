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
        self._client = httpx.Client(base_url=base_url, headers=headers, timeout=15)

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
