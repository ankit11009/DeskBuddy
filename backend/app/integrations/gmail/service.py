import base64
import binascii
import re
from email.errors import MessageError
from email.headerregistry import AddressHeader
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import SMTP, default
from html.parser import HTMLParser
from typing import Any
from unicodedata import category
from uuid import UUID

from email_validator import EmailNotValidError, validate_email

from app.integrations.google.client import GMAIL_URL, GoogleFailure, GoogleHTTP
from app.integrations.google.credentials import Access
from app.integrations.schemas import EmailAction, GoogleRead
from app.rag.errors import ChatError

SAFE_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
MESSAGE_ID = re.compile(r"<[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,160}@[A-Za-z0-9.-]{1,120}>")


class HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "template", "head"):
            self.hidden += 1
        elif tag in ("p", "br", "div", "li", "blockquote") and not self.hidden:
            self.text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "template", "head") and self.hidden:
            self.hidden -= 1

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.text.append(data)


def provider_id(value: object) -> str:
    if not isinstance(value, str) or not SAFE_ID.fullmatch(value):
        raise ChatError("gmail_message_invalid", 422)
    return value


def objects(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ChatError("gmail_message_invalid", 422)
    return value


def read_headers(payload: object, *, unique: tuple[str, ...] = ()) -> dict[str, str]:
    if not isinstance(payload, dict):
        raise ChatError("gmail_message_invalid", 422)
    raw = objects(payload.get("headers", []))
    if unique and len(raw) > 100:
        raise ChatError("gmail_reply_header_invalid", 422)
    result = {}
    for item in raw[:100]:
        name, value = item.get("name"), item.get("value")
        if not isinstance(name, str) or not isinstance(value, str):
            raise ChatError("gmail_message_invalid", 422)
        key = name.lower()
        if key in unique and (key in result or len(value) > 1024):
            raise ChatError("gmail_reply_header_invalid", 422)
        result[key] = value[:1024]
    return result


def plain(value: str, limit: int) -> str:
    return "".join(char for char in value if char == "\n" or category(char) not in ("Cc", "Cf"))[
        :limit
    ]


def decode_data(value: str) -> bytes:
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ChatError("gmail_mime_invalid", 422) from exc


def text_body(payload: object) -> str:
    if not isinstance(payload, dict):
        raise ChatError("gmail_mime_invalid", 422)
    stack = [(0, payload)]
    html_fallback = ""
    for _ in range(128):
        if not stack:
            break
        depth, part = stack.pop()
        if depth >= 8 or part.get("filename"):
            continue
        fields = read_headers(part, unique=("content-disposition", "content-type"))
        if "attachment" in fields.get("content-disposition", "").lower():
            continue
        kind, body = part.get("mimeType"), part.get("body", {})
        if not isinstance(body, dict):
            raise ChatError("gmail_mime_invalid", 422)
        if kind in ("text/plain", "text/html") and isinstance((value := body.get("data")), str):
            mime_type = EmailMessage()
            try:
                mime_type["Content-Type"] = fields.get("content-type", "text/plain")
            except (MessageError, ValueError) as exc:
                raise ChatError("gmail_mime_invalid", 422) from exc
            charset = mime_type.get_content_charset() or "utf-8"
            raw = decode_data(value)
            try:
                content = raw.decode(charset, errors="replace")
            except (LookupError, UnicodeError):
                content = raw.decode("utf-8", errors="replace")
            if kind == "text/plain":
                return plain(content, 5000)
            if not html_fallback:
                html = HTMLText()
                try:
                    html.feed(content)
                    html.close()
                except (AssertionError, ValueError) as exc:
                    raise ChatError("gmail_mime_invalid", 422) from exc
                html_fallback = plain("".join(html.text), 5000)
        stack.extend((depth + 1, child) for child in reversed(objects(part.get("parts", []))[:20]))
    return html_fallback


def mailbox(value: str) -> str:
    message = EmailMessage()
    try:
        message["To"] = value
        header = message["To"]
        if (
            not isinstance(header, AddressHeader)
            or getattr(header, "defects", False)
            or len(header.addresses) != 1
        ):
            raise ValueError("Expected one mailbox")
        data = validate_email(
            header.addresses[0].addr_spec,
            check_deliverability=False,
            allow_smtputf8=False,
        )
        if not data.ascii_email:
            raise ValueError("Expected an ASCII SMTP mailbox")
        return data.ascii_email
    except (EmailNotValidError, MessageError, ValueError) as exc:
        raise ChatError("gmail_recipient_invalid", 422) from exc


def summary(message: dict[str, Any]) -> dict[str, Any]:
    selected = read_headers(message.get("payload", {}))
    return {
        "id": provider_id(message.get("id")),
        "thread_id": provider_id(message.get("threadId")),
        "from": plain(selected.get("from", ""), 240),
        "subject": plain(selected.get("subject", ""), 200),
        "date": plain(selected.get("date", ""), 100),
        "snippet": plain(str(message.get("snippet", "")), 300),
    }


def outbound_id(execution: UUID) -> str:
    return f"<nexus-{execution.hex}@nexus.invalid>"


def outbound_message(payload: dict[str, Any], execution: UUID) -> EmailMessage:
    message = EmailMessage(policy=SMTP)
    message["From"], message["To"], message["Subject"] = (
        payload["sender"],
        payload["recipient"],
        payload["subject"],
    )
    message["Message-ID"] = outbound_id(execution)
    message["X-Nexus-Action"] = execution.hex
    if parent := payload.get("in_reply_to"):
        if not MESSAGE_ID.fullmatch(parent):
            raise ChatError("gmail_reply_header_invalid", 422)
        message["In-Reply-To"] = parent
        message["References"] = parent
    message.set_content(payload["body"])
    return message


def mime(payload: dict[str, Any], execution: UUID) -> dict[str, str]:
    message = outbound_message(payload, execution)
    raw = {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()}
    if thread := payload.get("thread_id"):
        raw["threadId"] = provider_id(thread)
    return raw


class Gmail:
    def __init__(self, http: GoogleHTTP) -> None:
        self.http = http

    async def get(self, access: Access, message: str, *, metadata: bool = False) -> dict[str, Any]:
        query = {"format": "metadata" if metadata else "full"}
        return await self.http.request(
            "GET",
            f"{GMAIL_URL}/messages/{provider_id(message)}",
            token=access.token,
            params=query,
            limit=self.http.settings.gmail_max_message_size,
            read=True,
        )

    async def search(self, access: Access, data: GoogleRead) -> dict[str, Any]:
        count = min(data.limit, self.http.settings.gmail_max_search_results)
        params: dict[str, str | int | bool] = {
            "q": data.query or "",
            "maxResults": count,
            "includeSpamTrash": False,
        }
        if data.page_token:
            params["pageToken"] = data.page_token
        response = await self.http.request(
            "GET", f"{GMAIL_URL}/messages", token=access.token, params=params, read=True
        )
        messages = []
        # Metadata reads are sequential and bounded by both result count and the read-run deadline.
        for entry in objects(response.get("messages", []))[:count]:
            messages.append(
                summary(await self.get(access, provider_id(entry.get("id")), metadata=True))
            )
        return {"messages": messages, "next_page_token": response.get("nextPageToken")}

    async def read(self, access: Access, data: GoogleRead) -> dict[str, Any]:
        message = await self.get(access, data.message_id or "")
        selected = text_body(message.get("payload", {}))
        thread = await self.http.request(
            "GET",
            f"{GMAIL_URL}/threads/{provider_id(message.get('threadId'))}",
            token=access.token,
            params={
                "format": "metadata",
                "fields": "messages(id,threadId,snippet,payload(headers))",
            },
            limit=self.http.settings.gmail_max_message_size,
            read=True,
        )
        return {
            "message": {**summary(message), "body": selected},
            "thread": [summary(row) for row in objects(thread.get("messages", []))[-5:]],
        }

    async def prepare(self, access: Access, data: EmailAction) -> dict[str, Any]:
        result: dict[str, Any] = {"sender": mailbox(access.email), "body": data.body}
        if not data.reply_to:
            result.update(recipient=mailbox(str(data.recipient)), subject=data.subject)
            return result
        original = await self.get(access, data.reply_to, metadata=True)
        head = read_headers(
            original.get("payload"), unique=("reply-to", "from", "subject", "message-id")
        )
        recipient = mailbox(head.get("reply-to") or head.get("from", ""))
        subject = head.get("subject", "").strip()
        parent = head.get("message-id", "")
        if (
            not MESSAGE_ID.fullmatch(parent)
            or not subject
            or len(subject) > 200
            or any(ord(char) < 32 or ord(char) == 127 for char in subject)
        ):
            raise ChatError("gmail_reply_header_invalid", 422)
        if (data.recipient and mailbox(str(data.recipient)) != recipient) or (
            data.subject and data.subject != subject
        ):
            raise ChatError("gmail_thread_target_mismatch", 422)
        result.update(
            recipient=recipient,
            subject=subject,
            in_reply_to=parent,
            thread_id=provider_id(original.get("threadId")),
            reply_to=data.reply_to,
        )
        return result

    async def send(self, access: Access, payload: dict[str, Any], execution: UUID) -> str:
        if payload["sender"] != mailbox(access.email):
            raise ChatError("google_account_mismatch", 409)
        request = mime(payload, execution)
        if len(request["raw"].encode()) > self.http.settings.gmail_max_message_size:
            raise ChatError("gmail_message_too_large", 422)
        response = await self.http.request(
            "POST",
            f"{GMAIL_URL}/messages/send",
            token=access.token,
            body=request,
            write=True,
        )
        try:
            return provider_id(response.get("id"))
        except ChatError as exc:
            raise GoogleFailure("gmail_send_unconfirmed", uncertain=True) from exc

    async def reconcile(
        self, access: Access, payload: dict[str, Any], execution: UUID
    ) -> str | None:
        response = await self.http.request(
            "GET",
            f"{GMAIL_URL}/messages",
            token=access.token,
            params={
                "labelIds": "SENT",
                "q": f"rfc822msgid:{outbound_id(execution)[1:-1]}",
                "maxResults": 3,
            },
            read=True,
        )
        expected = outbound_message(payload, execution)
        for item in objects(response.get("messages", []))[:3]:
            identifier = provider_id(item.get("id"))
            message = await self.http.request(
                "GET",
                f"{GMAIL_URL}/messages/{identifier}",
                token=access.token,
                params={"format": "raw"},
                limit=self.http.settings.gmail_max_message_size,
                read=True,
            )
            if message.get("id") == identifier and self.matches(
                message, expected, payload.get("thread_id")
            ):
                return identifier
        return None

    @staticmethod
    def matches(message: dict[str, Any], expected: EmailMessage, thread: str | None) -> bool:
        labels, raw = message.get("labelIds"), message.get("raw")
        if (
            not isinstance(labels, list)
            or "SENT" not in labels
            or not isinstance(raw, str)
            or (thread and thread != message.get("threadId"))
        ):
            return False
        try:
            found = BytesParser(policy=default.clone(raise_on_defect=True)).parsebytes(
                decode_data(raw)
            )
            if (
                found.get_content_type() != "text/plain"
                or found.get_content_disposition() == "attachment"
                or any(
                    name in found for name in ("cc", "bcc", "resent-to", "resent-cc", "resent-bcc")
                )
            ):
                return False
            for header in (
                "from",
                "to",
                "subject",
                "message-id",
                "x-nexus-action",
                "in-reply-to",
                "references",
            ):
                actual, approved = found.get_all(header, []), expected.get_all(header, [])
                if header in ("from", "to"):
                    if len(actual) != 1 or mailbox(str(actual[0])) != mailbox(str(approved[0])):
                        return False
                elif [str(item) for item in actual] != [str(item) for item in approved]:
                    return False
            body, approved_body = found.get_content(), expected.get_content()
            return (
                isinstance(body, str)
                and isinstance(approved_body, str)
                and (body.replace("\r\n", "\n") == approved_body)
            )
        except (ChatError, MessageError, UnicodeError, ValueError, LookupError):
            return False
