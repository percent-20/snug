"""Open share links: anyone with the URL, no email address and no code.

Restricted links keep their email list and verification. Open links work
without SMTP, still honour the NDA and expiry, and show up in analytics as
anonymous visits.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from snug.analytics import summary
from snug.analytics.models import Visit
from snug.audit.models import AuditEvent
from snug.documents import ingest
from snug.documents.models import Document, DocumentVersion
from snug.links import service
from snug.links.models import Link
from snug.nda.models import NdaVersion
from snug.rooms.models import Folder, Room, RoomDocument
from tests.pdfs import chunks, make_pdf

pytestmark = pytest.mark.django_db

INVESTOR = "priya@northfield.example"
ADMIN = "ruth@fernlea.example"


@pytest.fixture
def document(data_folder: Any) -> Document:
    deck = Document.objects.create(title="Seed deck")
    pdf = make_pdf((960, 540), (960, 540))
    ingest.ingest(deck, chunks(pdf), filename="deck.pdf", uploaded_by=None)
    return deck


@pytest.fixture
def room() -> Room:
    room = Room.objects.create(name="Seed round")
    pitch = Folder.objects.create(room=room, name="Pitch")
    deck = Document.objects.create(title="Seed deck")
    DocumentVersion.objects.create(
        document=deck,
        number=1,
        size_bytes=1,
        sha256="0" * 64,
        page_count=2,
        page_sizes=[[960, 540]] * 2,
    )
    RoomDocument.objects.create(room=room, document=deck, folder=pitch)
    return room


def issued_url(client: Client) -> str:
    page = client.get("/admin/links/issued", secure=True).content.decode()
    start = page.index('id="issued-link">') + len('id="issued-link">')
    return page[start : page.index("</span>", start)]


def token_of(url: str) -> str:
    return url.rsplit("/v/", 1)[1]


def create_open(client: Client, path: str, **fields: str) -> Any:
    data = {"access": "open", "note": "Public teaser", "allow_download": "on", "action": "copy"}
    data.update(fields)
    return client.post(path, data, secure=True)


def open_as_visitor(token: str) -> Client:
    browser = Client(REMOTE_ADDR="203.0.113.40")
    landing = browser.get(f"/v/{token}", secure=True)
    assert landing.status_code == 200
    opened = browser.post(f"/v/{token}/open", secure=True)
    assert opened.status_code == 303
    return browser


# ---------------------------------------------------------------- creating


def test_the_new_link_form_offers_open_and_restricted_access(
    admin_browser: Client, document: Document
) -> None:
    page = admin_browser.get(f"/admin/links/for/{document.token}", secure=True).content.decode()
    assert "Anyone with the link" in page
    assert "Restricted to specific emails" in page
    assert 'name="access"' in page


def test_an_admin_can_create_an_open_document_link_without_an_email(
    admin_browser: Client, document: Document
) -> None:
    response = create_open(admin_browser, f"/admin/links/for/{document.token}")
    assert response.status_code == 302
    link = Link.objects.get()
    assert link.open_access
    assert not link.require_verification
    assert link.email == ""
    assert link.entries == ""
    assert link.recipient == "Anyone with the link"
    assert issued_url(admin_browser).startswith("https://snug.example.com/v/")


def test_an_admin_can_create_an_open_room_link_without_an_email(
    admin_browser: Client, room: Room
) -> None:
    response = create_open(admin_browser, f"/admin/links/for-room/{room.token}")
    assert response.status_code == 302
    link = Link.objects.get()
    assert link.open_access and link.room == room
    assert link.recipient == "Anyone with the link"


def test_creating_an_open_link_does_not_need_email_to_be_set_up(
    admin_browser: Client, document: Document
) -> None:
    page = admin_browser.get(f"/admin/links/for/{document.token}", secure=True).content.decode()
    assert "Create and copy" in page
    create_open(admin_browser, f"/admin/links/for/{document.token}")
    assert Link.objects.get().open_access


def test_a_restricted_link_still_needs_an_email(admin_browser: Client, document: Document) -> None:
    response = admin_browser.post(
        f"/admin/links/for/{document.token}",
        {"access": "restricted", "email": "", "require_verification": "on"},
        secure=True,
    )
    assert response.status_code == 400
    assert not Link.objects.exists()


def test_existing_links_stay_restricted_when_the_new_field_is_absent(document: Document) -> None:
    issued = service.create(
        document=document,
        email=INVESTOR,
        note="",
        expires_at=None,
        require_verification=True,
        allow_download=True,
        created_by=None,
    )
    issued.link.refresh_from_db()
    assert not issued.link.open_access
    assert issued.link.email == INVESTOR
    assert issued.link.admits(INVESTOR)


# ---------------------------------------------------------------- viewing


def test_an_open_document_link_asks_for_no_email_and_then_shows_the_document(
    admin_browser: Client, document: Document
) -> None:
    create_open(admin_browser, f"/admin/links/for/{document.token}")
    token = token_of(issued_url(admin_browser))
    stranger = Client()
    page = stranger.get(f"/v/{token}", secure=True)
    html = page.content.decode()
    assert page.status_code == 200
    assert "Email address" not in html
    assert "Send code" not in html
    assert "Open Seed deck" in html

    opened = stranger.post(f"/v/{token}/open", secure=True)
    assert opened.status_code == 303
    reader = stranger.get(f"/v/{token}", secure=True)
    assert reader.status_code == 200
    assert 'alt="Page 1 of 2"' in reader.content.decode()


def test_an_open_room_link_lists_the_room_without_an_email(
    admin_browser: Client, room: Room
) -> None:
    create_open(admin_browser, f"/admin/links/for-room/{room.token}")
    token = token_of(issued_url(admin_browser))
    visitor = open_as_visitor(token)
    page = visitor.get(f"/v/{token}", secure=True)
    html = page.content.decode()
    assert page.status_code == 200
    assert "Seed round" in html
    assert "Seed deck" in html
    assert "Pitch" in html


def test_an_email_restricted_link_still_refuses_the_wrong_address(
    admin_browser: Client, document: Document, email_on: None
) -> None:
    admin_browser.post(
        f"/admin/links/for/{document.token}",
        {
            "access": "restricted",
            "email": INVESTOR,
            "require_verification": "on",
            "allow_download": "on",
        },
        secure=True,
    )
    token = token_of(issued_url(admin_browser))
    stranger = Client()
    landing = stranger.get(f"/v/{token}", secure=True).content.decode()
    assert "Email address" in landing
    refused = stranger.post(
        f"/v/{token}/code/send", {"email": "other@elsewhere.example"}, secure=True
    )
    assert refused.status_code == 400
    assert "not sent to that address" in refused.content.decode()
    reader = stranger.get(f"/v/{token}", secure=True)
    assert reader.status_code == 200
    assert "Email address" in reader.content.decode()


def test_an_open_link_still_asks_for_the_nda_when_required(
    admin_browser: Client, document: Document
) -> None:
    NdaVersion.objects.create(number=1, text="Keep this confidential.", sha256="a" * 64)
    create_open(admin_browser, f"/admin/links/for/{document.token}", require_nda="on")
    token = token_of(issued_url(admin_browser))
    visitor = open_as_visitor(token)
    blocked = visitor.get(f"/v/{token}", secure=True)
    assert blocked.status_code == 303
    assert blocked["Location"].endswith("/nda")
    nda = visitor.get(f"/v/{token}/nda", secure=True)
    assert nda.status_code == 200
    accepted = visitor.post(
        f"/v/{token}/nda",
        {"name": "Alex Rivera", "accept": "on", "version": "1"},
        secure=True,
    )
    assert accepted.status_code == 303
    reader = visitor.get(f"/v/{token}", secure=True)
    assert reader.status_code == 200
    assert 'alt="Page 1 of 2"' in reader.content.decode()


def test_an_expired_open_link_is_unavailable(admin_browser: Client, document: Document) -> None:
    create_open(admin_browser, f"/admin/links/for/{document.token}")
    link = Link.objects.get()
    link.expires_at = timezone.now() - timedelta(minutes=1)
    link.save(update_fields=["expires_at"])
    token = token_of(issued_url(admin_browser))
    page = Client().get(f"/v/{token}", secure=True)
    assert page.status_code == 404


# ---------------------------------------------------------------- analytics


def test_an_open_link_visit_is_logged_as_anonymous(
    admin_browser: Client, document: Document
) -> None:
    create_open(admin_browser, f"/admin/links/for/{document.token}")
    token = token_of(issued_url(admin_browser))
    visitor = open_as_visitor(token)
    reader = visitor.get(f"/v/{token}", secure=True)
    assert reader.status_code == 200
    visit = Visit.objects.get()
    assert visit.document == document
    overview = admin_browser.get("/admin/", secure=True).content.decode()
    assert "Anonymous visitor" in overview
    people = admin_browser.get("/admin/people/", secure=True).content.decode()
    assert "Anonymous visitor" in people
    audit = admin_browser.get("/admin/audit/", secure=True).content.decode()
    assert "Anonymous visitor" in audit or "viewer.document_viewed" in audit
    assert AuditEvent.objects.filter(action="viewer.document_viewed").exists()
    assert AuditEvent.objects.filter(action="viewer.opened").exists()


def test_an_open_link_form_error_keeps_verification_ticked_for_restricted_links(
    admin_browser: Client, document: Document
) -> None:
    response = admin_browser.post(
        f"/admin/links/for/{document.token}",
        {"access": "open", "expires": "not-a-date", "allow_download": "on"},
        secure=True,
    )
    assert response.status_code == 400
    page = response.content.decode()
    assert 'name="require_verification" checked' in page
    assert not Link.objects.exists()


def test_reissuing_an_open_link_does_not_offer_email(
    admin_browser: Client, document: Document, email_on: None
) -> None:
    create_open(admin_browser, f"/admin/links/for/{document.token}")
    issued_url(admin_browser)
    link = Link.objects.get()
    page = admin_browser.get(f"/admin/links/{link.ref}/reissue", secure=True).content.decode()
    assert "New link to copy" in page
    assert "New link by email" not in page
    before = link.token_hash
    refused = admin_browser.post(
        f"/admin/links/{link.ref}/reissue", {"action": "email"}, secure=True
    )
    assert refused.status_code == 302
    link.refresh_from_db()
    assert link.token_hash == before


@pytest.mark.usefixtures("email_on")
def test_an_open_link_first_open_email_links_to_that_visitor(
    admin_browser: Client, document: Document, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.core import mail as django_mail

    from snug.accounts.models import Admin
    from snug.core import mail

    monkeypatch.setattr(mail, "in_background", lambda task: task())
    Admin.objects.filter(email="ruth@fernlea.example").update(notify_first_open=True)
    create_open(admin_browser, f"/admin/links/for/{document.token}")
    token = token_of(issued_url(admin_browser))
    visitor = open_as_visitor(token)
    assert visitor.get(f"/v/{token}", secure=True).status_code == 200
    visit = Visit.objects.get()
    message = next(m for m in django_mail.outbox if "opened" in m.subject)
    assert "Anonymous visitor" in message.subject
    assert f"/admin/people/#{summary.anchor(visit.email)}" in message.body
    assert f"/admin/people/#{summary.anchor('Anonymous visitor')}" not in message.body
