from unittest.mock import Mock

import pytest
import requests

from frontend.api_client import APIClient, APIError


def response(payload: object, *, status_code: int = 200) -> Mock:
    result = Mock()
    result.status_code = status_code
    result.ok = 200 <= status_code < 400
    result.content = b"response"
    result.json.return_value = payload
    return result


def test_login_uses_form_endpoint_and_stores_token() -> None:
    session = Mock()
    session.request.return_value = response({"access_token": "session-token"})
    client = APIClient("http://backend.test/", session=session)

    result = client.login("alice@example.com", "a password")

    assert result["access_token"] == "session-token"
    assert client.token == "session-token"
    args, kwargs = session.request.call_args
    assert args == ("POST", "http://backend.test/api/v1/auth/token")
    assert kwargs["data"] == {
        "username": "alice@example.com",
        "password": "a password",
    }
    assert kwargs["headers"] == {}


def test_authenticated_chat_sends_token_and_existing_schema() -> None:
    session = Mock()
    session.request.return_value = response(
        {"answer": "Grounded answer", "conversation_id": "conversation-1"}
    )
    client = APIClient("http://backend.test", token="secret-token", session=session)

    result = client.chat("What is the policy?", "conversation-1")

    assert result["answer"] == "Grounded answer"
    _, kwargs = session.request.call_args
    assert kwargs["headers"]["Authorization"] == "Bearer secret-token"
    assert kwargs["json"] == {
        "message": "What is the policy?",
        "conversation_id": "conversation-1",
    }


def test_upload_uses_multipart_and_propagates_api_errors() -> None:
    session = Mock()
    session.request.return_value = response(
        {"detail": "You do not have permission to perform this action"},
        status_code=403,
    )
    client = APIClient("http://backend.test", token="token", session=session)

    with pytest.raises(APIError, match="do not have permission") as error:
        client.upload_document(
            filename="policy.txt",
            content=b"policy text",
            content_type="text/plain",
        )

    assert error.value.status_code == 403
    _, kwargs = session.request.call_args
    assert kwargs["files"]["file"] == ("policy.txt", b"policy text", "text/plain")
    assert kwargs["data"] == {"access_scope": "employee"}


def test_approval_list_and_actions_use_protected_endpoints() -> None:
    session = Mock()
    session.request.side_effect = [
        response({"approvals": [{"id": "approval-1"}]}),
        response({"status": "approved"}),
    ]
    client = APIClient("http://backend.test", token="token", session=session)

    approvals = client.list_approvals()
    result = client.approve("approval-1")

    assert approvals == [{"id": "approval-1"}]
    assert result["status"] == "approved"
    first_call, second_call = session.request.call_args_list
    assert first_call.args[:2] == ("GET", "http://backend.test/api/v1/approvals")
    assert second_call.args[:2] == (
        "POST",
        "http://backend.test/api/v1/approvals/approval-1/approve",
    )
    assert second_call.kwargs["headers"]["Authorization"] == "Bearer token"


def test_network_errors_are_presented_without_transport_details() -> None:
    session = Mock()
    session.request.side_effect = requests.ConnectionError("private host details")
    client = APIClient("http://backend.test", session=session)

    with pytest.raises(APIError, match="Could not reach the backend") as error:
        client.get_profile()

    assert error.value.status_code is None
    assert "private host details" not in str(error.value)
