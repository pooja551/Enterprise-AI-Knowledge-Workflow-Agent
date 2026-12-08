from __future__ import annotations

import os
import re
from typing import Any

import streamlit as st

if __package__:
    from frontend.api_client import APIClient, APIError
else:
    from api_client import APIClient, APIError

SUPPORTED_TYPES = ["pdf", "docx", "txt", "md", "markdown"]
REVIEWER_ROLES = {"approver", "admin"}
DOCUMENT_MANAGER_ROLES = {"support", "admin"}
INSUFFICIENT_CONTEXT_PREFIX = "I could not find sufficient information"


def _client() -> APIClient:
    return APIClient(
        os.getenv("BACKEND_URL", "http://localhost:8000"),
        token=st.session_state.get("access_token"),
    )


def _logout() -> None:
    for key in ("access_token", "profile", "conversation_id", "chat_history"):
        st.session_state.pop(key, None)


def _render_login() -> None:
    st.title("Enterprise AI Knowledge & Workflow Agent")
    st.caption("Sign in with your provisioned enterprise account.")
    with st.form("login_form"):
        username = st.text_input("Email")
        password = st.text_input(
            "Password",
            type="password",
        )
        submitted = st.form_submit_button("Sign in", type="primary")
    if submitted:
        if not username.strip() or not password:
            st.error("Enter your email and password.")
            return
        with st.spinner("Signing in..."):
            client = _client()
            token_response = client.login(username.strip(), password)
            st.session_state.access_token = token_response["access_token"]
            st.session_state.profile = client.get_profile()
            st.session_state.chat_history = []
            st.session_state.conversation_id = None
        st.rerun()


def _render_profile(profile: dict[str, Any]) -> None:
    st.sidebar.markdown(f"### {profile.get('display_name', 'User')}")
    st.sidebar.caption(profile.get("email", ""))
    st.sidebar.caption(f"Role: {profile.get('role', 'employee')}")
    if st.sidebar.button("Sign out", use_container_width=True):
        _logout()
        st.rerun()


def _render_chat(client: APIClient) -> None:
    st.title("Company knowledge chat")
    st.caption("Ask about policies or use the agent for supported ticket actions.")
    for item in st.session_state.get("chat_history", []):
        with st.chat_message(item["role"]):
            st.markdown(item["content"])
            if item["role"] == "assistant":
                _render_chat_metadata(item)

    message = st.chat_input("Ask a question or describe a supported action")
    if not message:
        return
    st.session_state.chat_history.append({"role": "user", "content": message})
    with st.chat_message("user"):
        st.markdown(message)
    with st.chat_message("assistant"):
        with st.spinner("Working on your request..."):
            result = client.chat(
                message,
                st.session_state.get("conversation_id"),
            )
        st.session_state.conversation_id = result.get("conversation_id")
        answer = result.get("answer", "The backend returned no answer.")
        st.markdown(answer)
        assistant_item = {"role": "assistant", "content": answer, **result}
        _render_chat_metadata(assistant_item)
        st.session_state.chat_history.append(assistant_item)


def _render_chat_metadata(item: dict[str, Any]) -> None:
    answer = str(item.get("answer", item.get("content", "")))
    if answer.startswith(INSUFFICIENT_CONTEXT_PREFIX):
        st.info("No sufficiently relevant company-document evidence was found.")
    if item.get("requires_approval"):
        st.warning(
            "This action is pending human approval. "
            "No sensitive action has been executed."
        )
        if item.get("approval_id"):
            st.code(f"Approval request: {item['approval_id']}")
    sources = item.get("sources") or []
    if sources:
        with st.expander(f"Sources and citations ({len(sources)})"):
            for index, source in enumerate(sources, start=1):
                document_name = source.get("document_name", "Company document")
                citation_source = source.get("source", "")
                page_number = source.get("page_number")
                st.markdown(f"**{index}. {document_name}**")
                if citation_source:
                    st.caption(f"Source: {citation_source}")
                if page_number is not None:
                    st.caption(f"Page: {page_number}")
                if source.get("similarity") is not None:
                    st.caption(f"Relevance: {source['similarity']:.3f}")


def _render_documents(client: APIClient, profile: dict[str, Any]) -> None:
    st.title("Company documents")
    if profile.get("role") not in DOCUMENT_MANAGER_ROLES:
        st.info("Document upload and deletion require the support or admin role.")
        _show_document_list(client)
        return

    st.subheader("Upload and ingest")
    with st.form("document_upload_form"):
        uploaded = st.file_uploader(
            "Choose a policy or reference file",
            type=SUPPORTED_TYPES,
        )
        access_scope = st.selectbox("Access scope", ["employee", "public"])
        submitted = st.form_submit_button("Upload document", type="primary")
    if submitted:
        if uploaded is None:
            st.error("Choose a file to upload.")
        else:
            with st.spinner("Uploading and ingesting document..."):
                result = client.upload_document(
                    filename=uploaded.name,
                    content=uploaded.getvalue(),
                    content_type=uploaded.type or "application/octet-stream",
                    access_scope=access_scope,
                )
            document = result["document"]
            message = (
                f"{document['name']} is {document['status']}."
                if not result.get("duplicate")
                else f"{document['name']} already exists."
            )
            st.success(message)
            st.rerun()
    _show_document_list(client, can_delete=True)


def _show_document_list(
    client: APIClient,
    *,
    can_delete: bool = False,
) -> None:
    st.subheader("Available documents")
    with st.spinner("Loading documents..."):
        documents = client.list_documents()
    if not documents:
        st.info("No accessible documents are available yet.")
        return
    for document in documents:
        columns = st.columns([5, 2, 1])
        with columns[0]:
            st.markdown(f"**{document['name']}**")
            st.caption(
                f"{document['status']} · {document['access_scope'] or 'unspecified'}"
            )
        with columns[1]:
            st.caption(f"{document['file_size']:,} bytes")
        if can_delete:
            with columns[2]:
                if st.button("Delete", key=f"delete-{document['id']}"):
                    with st.spinner("Deleting document..."):
                        client.delete_document(document["id"])
                    st.success(f"Deleted {document['name']}.")
                    st.rerun()


def _render_tickets(client: APIClient) -> None:
    st.title("Support tickets")
    st.subheader("Create a ticket")
    with st.form("ticket_create_form"):
        title = st.text_input("Title", max_chars=200)
        description = st.text_area("Description", max_chars=5000)
        priority = st.selectbox("Priority", ["low", "medium", "high", "urgent"])
        create_submitted = st.form_submit_button("Create ticket", type="primary")
    if create_submitted:
        if not 3 <= len(title.strip()) <= 200:
            st.error("Ticket title must be between 3 and 200 characters.")
            return
        if not 10 <= len(description.strip()) <= 5000:
            st.error("Ticket description must be between 10 and 5000 characters.")
            return
        with st.spinner("Creating ticket..."):
            result = client.create_support_ticket(
                title=title,
                description=description,
                priority=priority,
            )
        ticket_call = next(
            (
                call
                for call in result.get("tool_calls", [])
                if call.get("name") == "create_support_ticket"
            ),
            {},
        )
        st.success(result.get("answer", "Ticket request completed."))
        ticket_id = ticket_call.get("ticket_id")
        if ticket_id:
            st.session_state.last_ticket_id = ticket_id

    st.divider()
    st.subheader("Check status")
    with st.form("ticket_status_form"):
        ticket_id = st.text_input(
            "Ticket ID",
            value=st.session_state.get("last_ticket_id", ""),
            placeholder="TKT-...",
        )
        status_submitted = st.form_submit_button("Check status")
    if status_submitted:
        if not re.fullmatch(r"TKT-[A-Za-z0-9]{6,28}", ticket_id.strip(), re.IGNORECASE):
            st.error("Enter a valid ticket ID, such as TKT-ABC123.")
            return
        with st.spinner("Looking up ticket..."):
            result = client.get_ticket_status(ticket_id.strip())
        st.info(result.get("answer", "No ticket status was returned."))

    st.divider()
    st.subheader("Request ticket closure")
    st.caption("The ticket remains open until an authorized reviewer approves.")
    with st.form("ticket_approval_form"):
        approval_ticket_id = st.text_input(
            "Ticket ID for approval",
            value=st.session_state.get("last_ticket_id", ""),
            placeholder="TKT-...",
        )
        approval_submitted = st.form_submit_button("Request closure approval")
    if approval_submitted:
        if not re.fullmatch(
            r"TKT-[A-Za-z0-9]{6,28}",
            approval_ticket_id.strip(),
            re.IGNORECASE,
        ):
            st.error("Enter a valid ticket ID, such as TKT-ABC123.")
            return
        with st.spinner("Creating approval request..."):
            approval = client.create_approval(approval_ticket_id.strip())
        st.success(
            f"Approval request {approval['id']} is {approval['status']}. "
            "The ticket has not been closed."
        )


def _render_approvals(
    client: APIClient,
    profile: dict[str, Any],
) -> None:
    st.title("Approval requests")
    can_review = profile.get("role") in REVIEWER_ROLES
    with st.spinner("Loading approval requests..."):
        approvals = client.list_approvals()
    if not approvals:
        st.info("There are no approval requests available to you.")
        return

    own_id = str(profile.get("id", ""))
    for approval in approvals:
        requester_id = str(approval.get("requester_id", ""))
        status_value = approval.get("status", "unknown")
        ticket_id = approval.get("action_arguments", {}).get(
            "ticket_id",
            "Unknown ticket",
        )
        with st.container(border=True):
            st.markdown(f"**{approval.get('requested_action', 'Action')}**")
            st.caption(f"Ticket: {ticket_id} · Status: {status_value}")
            st.caption(f"Request ID: {approval.get('id', '')}")
            st.caption(f"Expires: {approval.get('expires_at', 'unknown')}")
            is_own_request = requester_id == own_id
            if status_value == "pending" and can_review:
                if is_own_request:
                    st.info("You cannot review your own approval request.")
                else:
                    approve_column, reject_column, _ = st.columns([1, 1, 4])
                    with approve_column:
                        if st.button(
                            "Approve",
                            key=f"approve-{approval['id']}",
                            type="primary",
                        ):
                            with st.spinner("Approving and executing action..."):
                                updated = client.approve(approval["id"])
                            execution_status = updated.get("execution_result", {}).get(
                                "status", "unknown"
                            )
                            st.success(
                                f"Request {updated['status']}; execution result: "
                                f"{execution_status}."
                            )
                            st.rerun()
                    with reject_column:
                        if st.button("Reject", key=f"reject-{approval['id']}"):
                            with st.spinner("Rejecting request..."):
                                updated = client.reject(approval["id"])
                            st.success(f"Request {updated['status']}.")
                            st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Enterprise AI Agent",
        page_icon=":books:",
        layout="wide",
    )
    st.markdown(
        """
        <style>
        .block-container { max-width: 1180px; padding-top: 2rem; }
        [data-testid="stSidebar"] { border-right: 1px solid #e8ebf0; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.sidebar.title("Enterprise AI")
    if not st.session_state.get("access_token"):
        try:
            _render_login()
        except APIError as exc:
            st.error(str(exc))
        return

    client = _client()
    profile = st.session_state.get("profile")
    try:
        if not profile:
            with st.spinner("Loading your profile..."):
                profile = client.get_profile()
            st.session_state.profile = profile
        _render_profile(profile)
        pages = ["Chat", "Support tickets", "Approvals"]
        if profile.get("role") in DOCUMENT_MANAGER_ROLES:
            pages.insert(1, "Documents")
        page = st.sidebar.radio("Workspace", pages, label_visibility="collapsed")
        if page == "Chat":
            _render_chat(client)
        elif page == "Documents":
            _render_documents(client, profile)
        elif page == "Support tickets":
            _render_tickets(client)
        else:
            _render_approvals(client, profile)
    except APIError as exc:
        if exc.status_code == 401:
            _logout()
            st.warning("Your session has expired. Please sign in again.")
            st.rerun()
        st.error(str(exc))


if __name__ == "__main__":
    main()
