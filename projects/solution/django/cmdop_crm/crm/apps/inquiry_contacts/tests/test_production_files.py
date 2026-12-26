"""Files clients send by mail: listed, linked once, streamed with our own headers."""
import gzip
from unittest import SkipTest
from unittest.mock import patch

import httpx
from django.apps import apps
from django.core.cache import cache
from django.test import TestCase, override_settings
from pydantic import SecretStr
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Production mail requires the optional PostgreSQL inbox host.")

from django.contrib.auth import get_user_model

from cmdop_crm.communications import production_files, production_mail
from cmdop_crm.communications.models import ReplySource
from cmdop_crm.communications.production_files import (
    FILE_CAP, clean_name, kind_label, list_files, make_ref, read_ref, sniff,
)
from cmdop_crm.communications.registry import MailUnavailable

from .test_production_mail import GRANT, KEY, LATER, ProductionMailTests, thread, transport

ORIGIN = "https://files.example.invalid"
SECRET = SecretStr("s" * 40)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"x" * 64
HTML = b"<!DOCTYPE html><script>alert(1)</script>"


def message(attachments):
    return {"id": "m1", "grant_id": GRANT, "thread_id": "a1", "date": LATER, "body": "Hi",
            "from": [{"name": "Ann", "email": "ann@example.invalid"}], "attachments": attachments}


class FileUnitTests(TestCase):
    def test_names_kinds_and_sniffing(self):
        self.assertEqual(clean_name("../../etc/pass\u202ewd\x00.pdf"), "passwd.pdf")
        self.assertEqual(clean_name("C:\\Users\\a\\plan.docx"), "plan.docx")
        self.assertEqual(clean_name(None), "")
        self.assertEqual(len(clean_name("a" * 300)), 120)
        self.assertEqual([kind_label(t) for t in ("text/html; charset=UTF-8", "image/png", "application/pdf", None)],
                         ["HTML file", "Image", "PDF file", "File"])
        self.assertEqual([sniff(b) for b in (PNG, PDF, b"\xff\xd8\xff\xe0", b"GIF89a..", b"RIFF\0\0\0\0WEBPVP8",
                                             HTML, b"<svg")], ["png", "pdf", "jpeg", "gif", "webp", None, None])

    def test_refs_are_signed_and_bound_to_their_thread(self):
        from uuid import uuid4
        source, other = uuid4(), uuid4()
        ref = make_ref(source, "m1", "att1", 10)
        self.assertEqual((read_ref(ref, source).attachment_id, read_ref(ref, source).size), ("att1", 10))
        for bad in (ref[:-2] + "xx", make_ref(other, "m1", "att1", 10), "", None, "x" * 2000):
            with self.subTest(bad=str(bad)[:20]), self.assertRaises(MailUnavailable):
                read_ref(bad, source)

    def test_list_leaves_inline_parts_out_and_names_by_kind(self):
        from uuid import uuid4
        files = list_files(message([
            {"id": "a" * 44, "content_type": "text/html; charset=UTF-8", "size": 3625657, "is_inline": False},
            {"id": "b" * 10, "content_type": "image/png", "size": 10, "is_inline": True},
            {"id": "c" * 10, "content_type": "image/png", "size": 10, "content_id": "logo@x"},
            {"id": "d" * 10, "filename": "Plan\x07.pdf", "content_type": "application/pdf", "size": FILE_CAP + 1},
            {"id": "", "size": 1}, "junk"]), uuid4())
        self.assertEqual([(f["name"], f["named"], f["kind"], f["tooLarge"]) for f in files],
                         [("HTML file", False, "HTML file", False), ("Plan.pdf", True, "PDF file", True)])


class FileFlowTests(TestCase):
    # The production mail fixture, without running its own tests again.
    bind, poll, request = ProductionMailTests.bind, ProductionMailTests.poll, ProductionMailTests.request

    def setUp(self):
        ProductionMailTests.setUp(self)
        cache.clear()
        self.bind()
        self.poll([thread("a1")])
        self.source = ReplySource.objects.get()
        self.attachments = [{"id": "att-html", "content_type": "text/html; charset=UTF-8", "size": len(HTML),
                             "is_inline": False},
                            {"id": "att-png", "filename": "photo.png", "content_type": "image/png", "size": len(PNG)},
                            {"id": "att-pdf", "filename": "Offer – draft.pdf", "content_type": "application/pdf",
                             "size": len(PDF)}]

    def files(self):
        def handler(request):
            return httpx.Response(200, json={"data": [message(self.attachments)], "next_cursor": None})
        with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(production_mail, "tls_transport",
                                                                    transport(handler)):
            body = self.request(f"threads/{self.source.pk}/").json()
        self.assertEqual(body["state"], "ready")
        return {f["name"]: f for f in body["messages"][0]["files"]}

    def link(self, ref, user=None, origin=ORIGIN):
        token = str(AccessToken.for_user(user or self.user))
        with override_settings(CRM_FILES_ORIGIN=origin):
            return self.client.post(
                f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/inbox/threads/"
                f"{self.source.pk}/files/link/", {"ref": ref}, content_type="application/json",
                HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")

    def redeem(self, url, body=None, status=200, secret=SECRET, headers=None):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(status, content=body if body is not None else b"", headers=headers or {})
        token = url.rsplit("/f/", 1)[1]
        with override_settings(CRM_NYLAS_API_KEY=KEY, CRM_FILES_SERVICE_SECRET=SECRET), \
                patch.object(production_files, "sync_tls_transport", lambda: httpx.MockTransport(handler)):
            response = self.client.get(f"/apix/crm/files/{token}/", HTTP_HOST="localhost",
                                       HTTP_X_CRM_FILES_SECRET=secret.get_secret_value())
            content = b"".join(response.streaming_content) if response.streaming else response.content
        return response, content, seen

    def test_the_thread_lists_files_with_signed_refs(self):
        files = self.files()
        self.assertEqual(sorted(files), ["HTML file", "Offer – draft.pdf", "photo.png"])
        self.assertEqual(files["HTML file"]["named"], False)
        self.assertNotIn("att-png", files["photo.png"]["ref"])
        self.assertEqual(read_ref(files["photo.png"]["ref"], self.source.pk).attachment_id, "att-png")

    def test_a_link_works_once_and_streams_with_our_headers(self):
        files = self.files()
        self.assertEqual(self.link(files["photo.png"]["ref"], origin=None).status_code, 503)
        made = self.link(files["photo.png"]["ref"])
        self.assertEqual(made.status_code, 200, made.content)
        url = made.json()["url"]
        self.assertTrue(url.startswith(ORIGIN + "/f/"))
        self.assertEqual(made.json()["expiresIn"], 60)
        response, content, seen = self.redeem(url, PNG, headers={"content-type": "text/html", "set-cookie": "x=1"})
        self.assertEqual((response.status_code, content), (200, PNG))
        self.assertEqual(seen[0].url.path, f"/v3/grants/{GRANT}/attachments/att-png/download")
        self.assertEqual(dict(seen[0].url.params), {"message_id": "m1"})
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response["Content-Disposition"].startswith("inline;"))
        self.assertEqual(response["Content-Security-Policy"], "sandbox; default-src 'none'")
        self.assertEqual((response["X-Content-Type-Options"], response["Cache-Control"]), ("nosniff", "private, no-store"))
        self.assertFalse(response.has_header("Set-Cookie"))
        # One use only.
        self.assertEqual(self.redeem(url, PNG)[0].status_code, 404)

    def test_html_downloads_and_a_pdf_shows_unsandboxed_with_its_name(self):
        files = self.files()
        html, content, _ = self.redeem(self.link(files["HTML file"]["ref"]).json()["url"], HTML,
                                       headers={"content-disposition": 'attachment; filename="notice.html"'})
        self.assertEqual((html["Content-Type"], content), ("application/octet-stream", HTML))
        self.assertTrue(html["Content-Disposition"].startswith('attachment; filename="notice.html"'))
        self.assertEqual(html["Content-Security-Policy"], "sandbox; default-src 'none'")
        # No name from the provider at download time: the listed name, carried in the signed ref, is used.
        pdf, _, _ = self.redeem(self.link(files["Offer – draft.pdf"]["ref"]).json()["url"], PDF)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertIn("filename*=UTF-8''Offer%20%E2%80%93%20draft.pdf", pdf["Content-Disposition"])
        self.assertFalse(pdf.has_header("Content-Security-Policy"))

    def test_gzip_is_counted_decoded_and_the_cap_cuts_the_stream(self):
        files = self.files()
        big = b"A" * 5000
        response, content, _ = self.redeem(self.link(files["HTML file"]["ref"]).json()["url"], gzip.compress(big),
                                           headers={"content-encoding": "gzip"})
        self.assertEqual(content, big)
        with patch.object(production_files, "FILE_CAP", 1000):
            _, cut, _ = self.redeem(self.link(files["HTML file"]["ref"]).json()["url"], big)
        self.assertLessEqual(len(cut), 1000)

    def test_refusals_look_alike(self):
        files = self.files()
        ref = files["photo.png"]["ref"]
        self.assertEqual(self.redeem(self.link(ref).json()["url"], PNG, secret=SecretStr("w" * 40))[0].status_code, 404)
        self.assertEqual(self.redeem(self.link(ref).json()["url"] + "x", PNG)[0].status_code, 404)
        self.assertEqual(self.redeem(self.link(ref).json()["url"], status=404)[0].status_code, 410)
        self.assertEqual(self.redeem(self.link(ref).json()["url"], status=429)[0].status_code, 503)
        self.assertEqual(self.redeem(self.link(ref).json()["url"], status=302,
                                     headers={"location": "https://elsewhere.invalid/x"})[0].status_code, 410)
        self.assertEqual(self.link("not-a-ref").status_code, 400)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        self.assertEqual(self.link(ref, user=stranger).status_code, 403)
        # An old link is refused.
        url = self.link(ref).json()["url"]
        with patch("django.core.signing.time.time", return_value=__import__("time").time() + 120):
            self.assertEqual(self.redeem(url, PNG)[0].status_code, 404)
        # Losing mail access between the link and its use refuses it.
        url = self.link(ref).json()["url"]
        from cmdop_crm.communications.models import Mailbox
        from cmdop_crm.communications.registry import configure_binding
        box = Mailbox.objects.get()
        configure_binding(tenant_id=self.tenant.pk, mailbox_id=box.pk, expected_generation=box.binding_generation,
                          enabled=False)
        self.assertEqual(self.redeem(url, PNG)[0].status_code, 404)
        # Without the secret setting the route does not exist.
        url2 = make_ref(self.source.pk, "m1", "att-png", 1)
        with override_settings(CRM_FILES_SERVICE_SECRET=None):
            self.assertEqual(self.client.get(f"/apix/crm/files/{url2}/", HTTP_HOST="localhost").status_code, 404)
