"""HTTP contract on the registered synthetic PostgreSQL host, using real bearer tokens."""
from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("The selected inquiry contact host is not registered.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute, ReplySource
from cmdop_crm.communications.registry import observe_source
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject
from cmdop_crm.crm.apps.inquiry_contacts import api
from cmdop_crm.crm.apps.inquiry_contacts.models import InquiryContact
from cmdop_crm.crm.apps.inquiry_contacts.services import bind_inquiry_contact


class InquiryContactHTTPTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email="operator@example.invalid", password=None)
        self.tenant = Tenant.objects.create(enabled=True)
        self.project, self.access, self.source, self.mail_grant = self.inquiry(self.tenant)
        self.contact = Contact.objects.create(tenant=self.tenant, name="Synthetic contact")
        self.binding = ContactProject.objects.create(tenant=self.tenant, project=self.project, contact=self.contact)
        self.link = bind_inquiry_contact(tenant_id=self.tenant.pk, project_id=self.project.pk,
                                        source_id=self.source.pk, contact_binding_id=self.binding.pk,
                                        expected_source_generation=self.source.generation, expected_contact_id=self.contact.pk)
        # A previously registered occurrence can later have incomplete conversation history.
        observe_source(tenant_id=self.tenant.pk, mailbox_id=self.source.mailbox_id, route_id=self.source.route_id,
                       binding_generation=self.source.binding_generation, route_generation=self.source.route_generation,
                       expected_generation=self.source.generation, occurrence_ref=self.source.occurrence_ref,
                       source_revision="partial-observation", source_sha256="b" * 64, complete=False, eligible=False)
        self.source.refresh_from_db()
        self.token = str(AccessToken.for_user(self.user))
        self.url = self.route(self.tenant, self.project, self.source)

    def inquiry(self, tenant):
        project = Project.objects.create(tenant=tenant, enabled=True)
        member, _ = Membership.objects.get_or_create(tenant=tenant, user=self.user, defaults={"enabled": True})
        access = ProjectAccess.objects.create(membership=member, project=project, directory_read=True)
        box = Mailbox.objects.create(tenant=tenant, provider="fixture", physical_ref=str(uuid4()), enabled=True)
        route = MailRoute.objects.create(project=project, mailbox=box, sender_ref="private-sender",
                                         sender_address="private@example.invalid", enabled=True)
        grant = MailGrant.objects.create(route=route, access=access, read=True)
        source = ReplySource.objects.create(mailbox=box, route=route, occurrence_ref="private-occurrence",
                                            source_revision="private-revision", source_sha256="a" * 64, complete=True,
                                            binding_generation=box.binding_generation, route_generation=route.generation)
        return project, access, source, grant

    @staticmethod
    def route(tenant, project, source):
        return f"/apix/crm/tenants/{tenant.pk}/projects/{project.pk}/inquiries/{source.pk}/contact/"

    def request(self, *, url=None, token=None, method="get"):
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        with CaptureQueriesContext(connection) as captured:
            response = getattr(self.client, method)(url or self.url, HTTP_HOST="localhost", **headers)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response.get("Vary", "").split(", "))
        for query in captured:
            sql = query["sql"].lstrip().upper()
            if sql.startswith(("INSERT ", "UPDATE ", "DELETE ", "MERGE ")):
                self.assertNotIn('"CRM_', sql, "The linked-contact read wrote to a CRM table.")
        return response

    def test_ready_has_only_the_pinned_source_and_linked_card(self):
        self.assertIs(resolve(self.url).func.view_class, api.SelectedInquiryContactView)
        response = self.request()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"sourceId": str(self.source.pk), "state": "ready",
                                          "contact": {"id": str(self.contact.pk), "name": self.contact.name}})
        self.assertFalse(self.source.complete)
        self.assertFalse(self.mail_grant.send)

    def test_anonymous_invalid_expired_and_signed_out(self):
        expired = AccessToken.for_user(self.user)
        expired["exp"] = 1
        for token in ("", "invalid", str(expired)):
            with self.subTest(token_kind=bool(token)):
                response = self.request(token=token)
                self.assertEqual(response.status_code, 401)
                self.assertNotIn("contact", response.json())
                self.assertNotIn("sourceId", response.json())
        get_user_model().objects.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
        self.assertEqual(self.request().status_code, 401)

    def test_cutoff_after_snapshot_withholds_an_already_resolved_card(self):
        read = api.read_selected_contact

        def revoke_after_read(**scope):
            result = read(**scope)
            self.assertEqual(result["state"], "ready")
            get_user_model().objects.filter(pk=self.user.pk).update(
                tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return result

        with patch.object(api, "read_selected_contact", side_effect=revoke_after_read):
            response = self.request()
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("contact", response.json())
        self.assertNotIn("sourceId", response.json())

    def test_unlinked_withdrawn_and_hidden_binding_have_the_same_result(self):
        sibling, _, unlinked, _ = self.inquiry(self.tenant)
        self.assertEqual(self.request(url=self.route(self.tenant, sibling, unlinked)).json(),
                         {"sourceId": str(unlinked.pk), "state": "unavailable"})
        expected = {"sourceId": str(self.source.pk), "state": "unavailable"}
        ContactProject.objects.filter(pk=self.binding.pk).update(enabled=False)
        self.assertEqual(self.request().json(), expected)
        ContactProject.objects.filter(pk=self.binding.pk).update(enabled=True)
        InquiryContact.objects.filter(pk=self.link.pk).update(enabled=False)
        self.assertEqual(self.request().json(), expected)

    def test_foreign_source_and_revoked_grants_share_the_same_denial(self):
        sibling, _, sibling_source, _ = self.inquiry(self.tenant)
        foreign_tenant = Tenant.objects.create(enabled=True)
        foreign, _, foreign_source, _ = self.inquiry(foreign_tenant)
        expected = self.request(url=self.url.replace(str(self.source.pk), str(uuid4())))
        self.assertEqual(expected.status_code, 403)
        self.assertEqual(set(expected.json()), {"detail"})
        responses = [
            self.request(url=self.route(self.tenant, self.project, sibling_source)),
            self.request(url=self.route(self.tenant, sibling, self.source)),
            self.request(url=self.route(self.tenant, self.project, foreign_source)),
            self.request(url=self.route(self.tenant, foreign, foreign_source)),
        ]
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_read=False)
        responses.append(self.request())
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_read=True)
        MailGrant.objects.filter(pk=self.mail_grant.pk).update(read=False)
        responses.append(self.request())
        for response in responses:
            self.assertEqual((response.status_code, response.json()), (403, expected.json()))

    def test_client_cannot_select_a_contact_or_impersonate_an_actor(self):
        other = get_user_model().objects.create_user(email="other@example.invalid", password=None)
        self.assertEqual(self.request(token=str(AccessToken.for_user(other))).status_code, 403)
        for query in ("contactId", "user_id", "format"):
            self.assertEqual(self.request(url=f"{self.url}?{query}={self.contact.pk}").status_code, 400)
        self.assertEqual(self.request(method="post").status_code, 405)
