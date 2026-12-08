from __future__ import annotations

from typing import Any, Protocol
from urllib.parse import quote

import requests


class APIError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class HTTPResponse(Protocol):
    status_code: int
    ok: bool
    content: bytes

    def json(self) -> Any: ...


class HTTPSession(Protocol):
    def request(
        self,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> HTTPResponse: ...


class APIClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 30,
        session: HTTPSession | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.session = session or requests.Session()

    def login(self, username: str, password: str) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/auth/token",
            authenticated=False,
            data={"username": username, "password": password},
        )
        token = result.get("access_token")
        if not isinstance(token, str) or not token:
            raise APIError("The backend did not return an access token.")
        self.token = token
        return result

    def get_profile(self) -> dict[str, Any]:
        return self._request("GET", "/auth/me")

    def chat(
        self,
        message: str,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/chat",
            json={"message": message, "conversation_id": conversation_id},
        )

    def list_documents(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/documents")
        documents = result.get("documents")
        if not isinstance(documents, list):
            raise APIError("The backend returned an invalid document list.")
        return documents

    def upload_document(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str,
        access_scope: str = "employee",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/documents/upload",
            files={"file": (filename, content, content_type)},
            data={"access_scope": access_scope},
        )

    def delete_document(self, document_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/documents/{quote(document_id, safe='')}")

    def create_support_ticket(
        self,
        *,
        title: str,
        description: str,
        priority: str,
    ) -> dict[str, Any]:
        message = (
            "Create a support ticket\n"
            f"Title: {title}\n"
            f"Description: {description}\n"
            f"Priority: {priority}"
        )
        return self.chat(message)

    def get_ticket_status(self, ticket_id: str) -> dict[str, Any]:
        return self.chat(f"Check status of ticket {ticket_id}")

    def list_approvals(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/approvals")
        approvals = result.get("approvals")
        if not isinstance(approvals, list):
            raise APIError("The backend returned an invalid approval list.")
        return approvals

    def create_approval(self, ticket_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/approvals",
            json={
                "requested_action": "close_support_ticket",
                "ticket_id": ticket_id,
            },
        )

    def approve(self, approval_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/approvals/{quote(approval_id, safe='')}/approve",
        )

    def reject(self, approval_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/approvals/{quote(approval_id, safe='')}/reject",
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        headers = dict(kwargs.pop("headers", {}))
        if authenticated and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            response = self.session.request(
                method,
                f"{self.base_url}/api/v1{path}",
                headers=headers,
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise APIError(
                "Could not reach the backend. Check its URL and availability."
            ) from exc

        try:
            payload = response.json() if response.content else {}
        except ValueError as exc:
            raise APIError(
                "The backend returned an unreadable response.",
                status_code=response.status_code,
            ) from exc

        if not response.ok:
            detail = payload.get("detail") if isinstance(payload, dict) else None
            message = (
                detail
                if isinstance(detail, str)
                else f"Request failed with HTTP {response.status_code}."
            )
            raise APIError(message, status_code=response.status_code)
        if not isinstance(payload, dict):
            raise APIError(
                "The backend returned an unexpected response.",
                status_code=response.status_code,
            )
        return payload
