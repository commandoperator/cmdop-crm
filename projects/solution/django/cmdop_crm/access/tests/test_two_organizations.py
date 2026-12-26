"""Two organizations in one deployment: Team A and Team B never see or change each other's records.

The matrix walks every tenant-scoped route the production Web serves and asks it with the other organization's
tenant or project; nothing may answer 2xx. The owner of both sees each only under its own tenant.
"""
import re
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import URLPattern, URLResolver
from rest_framework_simplejwt.tokens import AccessToken

if not (apps.is_installed("cmdop_crm.access") and apps.is_installed("cmdop_crm.crm.apps.contacts")
        and apps.is_installed("cmdop_crm.communications")):
    raise SkipTest("Two organizations need the access, directory and mail hosts.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.access.services import (
    AccessUnavailable, OWNER_GRANTS, member_organizations, project_organization, provision_organization,
    name_owner_workspace, provision_owner_workspace, provision_planned_organizations,
)
from cmdop_crm.communications.models import Mailbox, MailRoute
from cmdop_crm.communications.production_mail import bind_organization_mailbox, physical_ref
from cmdop_crm.communications.registry import MailUnavailable
from cmdop_crm.crm.apps.contacts.services import create_record

GRANT_A = "00001111-1111-4222-8333-444455550001"
GRANT_B = "00001111-1111-4222-8333-444455550002"


def _routes(patterns, prefix=""):
    for item in patterns:
        if isinstance(item, URLResolver):
            yield from _routes(item.url_patterns, prefix + str(item.pattern))
        elif isinstance(item, URLPattern):
            yield prefix + str(item.pattern)


class TwoOrganizationsFixture:
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user(email="owner@example.invalid", password=None)
        self.team_a_staff = User.objects.create_user(email="team-a@example.invalid", password=None)
        self.team_a, _ = provision_organization(name="Team A", owner_user_id=self.owner.pk, projects=["Team A"])
        self.team_b, _ = provision_organization(name="Team B", owner_user_id=self.owner.pk, projects=["Team B"])
        provision_organization(name="Team A", owner_user_id=self.team_a_staff.pk, projects=["Team A"])
        self.team_a_project = Project.objects.get(tenant_id=self.team_a)
        self.team_b_project = Project.objects.get(tenant_id=self.team_b)
        self.records = {}
        for tenant, project in ((self.team_a, self.team_a_project), (self.team_b, self.team_b_project)):
            self.records[tenant] = create_record(actor_id=self.owner.pk, tenant_id=tenant, project_id=project.pk,
                                                 kind="contact", name="Alex Rivers", command_id=uuid4())

    def get(self, user, path):
        token = str(AccessToken.for_user(user))
        return self.client.get(path, HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")


class OrganizationProvisioningTests(TwoOrganizationsFixture, TestCase):
    def test_each_organization_has_its_own_name_project_membership_and_full_grants(self):
        self.assertEqual(set(Tenant.objects.values_list("display_name", flat=True)), {"Team A", "Team B"})
        for tenant in (self.team_a, self.team_b):
            membership = Membership.objects.get(tenant_id=tenant, user=self.owner)
            access = ProjectAccess.objects.get(membership=membership)
            self.assertEqual(access.project.tenant_id, tenant)
            self.assertTrue(all(getattr(access, name) for name in OWNER_GRANTS))
        self.assertEqual(Membership.objects.filter(user=self.team_a_staff).count(), 1)

    def test_a_second_run_creates_nothing_and_never_touches_the_other_organization(self):
        before = (Tenant.objects.count(), Project.objects.count(), Membership.objects.count(),
                  ProjectAccess.objects.count(), Tenant.objects.get(pk=self.team_b).policy_generation)
        tenant, created = provision_organization(name="Team A", owner_user_id=self.owner.pk, projects=["Team A"])
        self.assertEqual((tenant, created), (self.team_a, False))
        self.assertEqual(before, (Tenant.objects.count(), Project.objects.count(), Membership.objects.count(),
                                  ProjectAccess.objects.count(), Tenant.objects.get(pk=self.team_b).policy_generation))

    def test_a_planned_organization_is_completed_once_and_never_joined_by_a_stranger(self):
        def state():
            return (sorted(Tenant.objects.values_list("display_name", "policy_generation")), sorted(Project.objects.values_list("tenant__display_name", "display_name")),
                    ProjectAccess.objects.count(), Membership.objects.count())
        plan = {"Team A": ["Second"], "Team C": ["Team C"]}
        self.assertEqual(provision_planned_organizations(owner_user_id=self.owner.pk, organizations=plan), ["Team A", "Team C"])
        self.assertEqual(set(Project.objects.filter(tenant=self.team_a).values_list("display_name", flat=True)), {"Team A", "Second"},
                         "the project it had stays")
        self.assertFalse(ProjectAccess.objects.filter(membership__user=self.team_a_staff, project__display_name="Second").exists())
        before = state()
        self.assertEqual(provision_planned_organizations(owner_user_id=self.owner.pk, organizations=plan), [])
        self.assertEqual(state(), before, "a second run changes nothing")
        # Another owner: the name is taken, and the whole plan stops.
        with self.assertRaisesRegex(ValueError, "not this owner's"):
            provision_planned_organizations(owner_user_id=self.team_a_staff.pk, organizations={"Team D": ["Team D"], "Team B": ["Team B"]})
        self.assertEqual(state(), before)

    def test_the_first_organization_gets_its_name_once(self):
        person = get_user_model().objects.create_user(email="first@example.invalid", password=None)
        with self.assertRaises(ValueError):
            name_owner_workspace(owner_user_id=person.pk, name="Desk")
        provision_owner_workspace(user_id=person.pk)
        with self.assertRaisesRegex(ValueError, "not this owner's"):
            name_owner_workspace(owner_user_id=person.pk, name="Team A")
        self.assertTrue(name_owner_workspace(owner_user_id=person.pk, name="Desk"))
        generation = Tenant.objects.get(display_name="Desk").policy_generation
        self.assertFalse(name_owner_workspace(owner_user_id=person.pk, name="Desk"))
        self.assertEqual(Tenant.objects.get(display_name="Desk").policy_generation, generation)

    def test_names_are_checked_and_unique(self):
        for name, projects in ((" Team A", ["x"]), ("", ["x"]), ("A", []), ("A", ["x", "x"]), ("A", [" x"])):
            with self.subTest(name=name, projects=projects), self.assertRaises(ValueError):
                provision_organization(name=name, owner_user_id=self.owner.pk, projects=projects)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Tenant.objects.create(display_name="Team B")

    def test_the_single_owner_workspace_still_refuses_a_member_of_any_organization(self):
        self.assertFalse(provision_owner_workspace(user_id=self.owner.pk))

    def test_organizations_and_project_organization_follow_membership_and_access(self):
        self.assertEqual({t for t, _ in member_organizations(user_id=self.owner.pk)}, {self.team_a, self.team_b})
        self.assertEqual(member_organizations(user_id=self.team_a_staff.pk), [(self.team_a, "Team A")])
        self.assertEqual(project_organization(user_id=self.owner.pk, project_id=self.team_b_project.pk), self.team_b)
        with self.assertRaises(AccessUnavailable):
            project_organization(user_id=self.team_a_staff.pk, project_id=self.team_b_project.pk)
        Tenant.objects.filter(pk=self.team_b).update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            project_organization(user_id=self.owner.pk, project_id=self.team_b_project.pk)
        self.assertEqual(member_organizations(user_id=self.owner.pk), [(self.team_a, "Team A")])


class OrganizationMailboxTests(TwoOrganizationsFixture, TestCase):
    def test_a_mailbox_routes_to_one_project_of_one_organization(self):
        self.assertTrue(bind_organization_mailbox(member_user_id=self.owner.pk, project_id=self.team_a_project.pk,
                                                  grant_id=GRANT_A, mailbox_email="desk@team-a.invalid", region="us"))
        self.assertFalse(bind_organization_mailbox(member_user_id=self.owner.pk, project_id=self.team_a_project.pk,
                                                   grant_id=GRANT_A, mailbox_email="desk@team-a.invalid", region="us"))
        box = Mailbox.objects.get(physical_ref=physical_ref("us", GRANT_A))
        self.assertEqual(box.tenant_id, self.team_a)
        self.assertEqual(list(MailRoute.objects.filter(mailbox=box).values_list("project_id", flat=True)),
                         [self.team_a_project.pk])

    def test_the_same_mailbox_is_refused_for_the_other_organization(self):
        bind_organization_mailbox(member_user_id=self.owner.pk, project_id=self.team_a_project.pk,
                                  grant_id=GRANT_A, mailbox_email="desk@team-a.invalid", region="us")
        with self.assertRaises(MailUnavailable):
            bind_organization_mailbox(member_user_id=self.owner.pk, project_id=self.team_b_project.pk,
                                      grant_id=GRANT_A, mailbox_email="desk@team-a.invalid", region="us")
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Mailbox.objects.create(tenant_id=self.team_b, provider="nylas", physical_ref=physical_ref("us", GRANT_A))
        self.assertEqual(Mailbox.objects.filter(tenant_id=self.team_b).count(), 0)

    def test_a_member_cannot_bind_a_mailbox_to_another_organizations_project(self):
        with self.assertRaises(MailUnavailable):
            bind_organization_mailbox(member_user_id=self.team_a_staff.pk, project_id=self.team_b_project.pk,
                                      grant_id=GRANT_B, mailbox_email="desk@team-b.invalid", region="us")
        self.assertFalse(Mailbox.objects.exists())


@override_settings(ROOT_URLCONF="api.production_web_urls")
class OrganizationIsolationHTTPTests(TwoOrganizationsFixture, TestCase):
    def tenant_routes(self):
        from api.production_web_urls import urlpatterns

        routes = [r for r in _routes(urlpatterns) if "<uuid:tenant_id>" in r]
        self.assertGreaterEqual(len(routes), 10, routes)
        return routes

    def fill(self, route, tenant, project, record=None):
        path = route.replace("<uuid:tenant_id>", str(tenant)).replace("<uuid:project_id>", str(project))
        path = path.replace("<str:kind>", "contact").replace("<uuid:record_id>", str(record or uuid4()))
        path = re.sub(r"<uuid:[a-z_]+>", lambda _: str(uuid4()), path)
        path = re.sub(r"<(str|slug):[a-z_]+>", "x", path)
        path = re.sub(r"<int:[a-z_]+>", "1", path)
        self.assertNotIn("<", path)
        return "/" + path

    def test_every_tenant_route_refuses_the_other_organization(self):
        foreign = self.records[self.team_b]
        for route in self.tenant_routes():
            combos = ((self.team_b, self.team_b_project.pk), (self.team_a, self.team_b_project.pk),
                      (self.team_b, self.team_a_project.pk))
            if "<uuid:project_id>" not in route:
                combos = combos[:1]  # a tenant-wide route: only the other organization's tenant is foreign
            for tenant, project in combos:
                path = self.fill(route, tenant, project, foreign.id)
                with self.subTest(route=route, tenant=tenant == self.team_b, project=project):
                    response = self.get(self.team_a_staff, path)
                    self.assertGreaterEqual(response.status_code, 400, (path, response.content[:200]))
                    self.assertNotIn(str(foreign.id), response.content.decode())

    def test_sales_is_read_only_and_absent_without_the_app(self):
        from cmdop_crm import routes

        # A mark and a conversion are writes with their own switches (`lead_marks`, `lead_convert`, `deal_moves`) and their own tests.
        sales = [p for p in routes.sales() if "/sales/" in str(p.pattern) and not str(p.pattern).endswith(("/status/", "/convert/", "/attach/", "/convert/undo/", "/stage/", "/<int:change_id>/undo/", "/follow-up/"))]
        self.assertEqual(len(sales), 6 if apps.is_installed("cmdop_crm.crm.apps.sales") else 0)
        for item in sales:
            path = self.fill(str(item.pattern), self.team_b, self.team_b_project.pk)
            token = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.owner)}"}
            for method in ("post", "put", "patch", "delete"):
                response = getattr(self.client, method)(path, HTTP_HOST="localhost", **token)
                self.assertEqual(response.status_code, 405, (method, path))
        with patch.object(routes.apps, "is_installed", return_value=False):
            self.assertEqual(routes.sales(), [])

    def test_leads_of_two_organizations_never_meet_in_reading_marking_or_the_queue(self):
        if not apps.is_installed("cmdop_crm.crm.apps.sales"):
            self.skipTest("Leads come with the sales app.")
        from django.utils import timezone

        from cmdop_crm.crm.apps.sales.models import Lead, LeadSource
        from cmdop_crm.crm.apps.sales.services import record_intake

        leads = {}
        for tenant, project, name in ((self.team_a, self.team_a_project, "Ann A"), (self.team_b, self.team_b_project, "Bob B")):
            LeadSource.objects.create(project=project, key="site", name="Site", sender="arrived")
            # The same address and the same intake key in both: neither may join them.
            record_intake(tenant_id=tenant, project_id=project.pk, intake_key="form-1", received_at=timezone.now(), name=name,
                          source="site", email="same@example.invalid", message=f"Words for {name}")
            leads[tenant] = Lead.objects.get(project=project)
        base = "/apix/crm/tenants/{t}/projects/{p}/sales/"
        for tenant, project, other in ((self.team_a, self.team_a_project, self.team_b), (self.team_b, self.team_b_project, self.team_a)):
            own = self.get(self.owner, base.format(t=tenant, p=project.pk) + "leads/")
            self.assertEqual([row["id"] for row in own.json()["leads"]], [str(leads[tenant].pk)])
            detail = self.get(self.owner, base.format(t=tenant, p=project.pk) + f"leads/{leads[other].pk}/")
            self.assertGreaterEqual(detail.status_code, 400, "the owner of both, in the wrong organization")
            crossed = self.get(self.owner, base.format(t=other, p=project.pk) + "leads/")
            self.assertGreaterEqual(crossed.status_code, 400)

        def mark(user, tenant, project, lead, tail="status/", **body):
            return self.client.post(
                base.format(t=tenant, p=project.pk) + f"leads/{lead.pk}/{tail}",
                {"commandId": str(uuid4()), "expectedVersion": lead.version, **(body or {"status": "contacted"})}, content_type="application/json",
                HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

        def convert(user, tenant, project, lead):
            return mark(user, tenant, project, lead, "convert/", contactId=None, pipeline="new", evidence="x")
        foreign = leads[self.team_b]
        # An inquiry joins no deal across organizations, whichever side the address names.
        from cmdop_crm.crm.apps.sales.models import Deal
        from cmdop_crm.crm.apps.sales.services import configure_pipelines
        configure_pipelines(tenant_id=self.team_b, project_id=self.team_b_project.pk, pipelines=[{"key": "join", "name": "Join", "stages": [
            {"key": "first", "name": "First"}, {"key": "won", "name": "Won", "outcome": "won"}]}])
        pipeline = self.team_b_project.pipeline_set.get(key="join")
        theirs = Deal.objects.create(tenant_id=self.team_b, project=self.team_b_project, pipeline=pipeline, stage=pipeline.stages.get(key="first"), name="Theirs")
        for tenant, project in ((self.team_a, self.team_a_project), (self.team_a, self.team_b_project), (self.team_b, self.team_a_project)):
            answer = mark(self.owner, tenant, project, leads[self.team_a], "attach/", contactId=str(uuid4()), dealId=str(theirs.pk))
            self.assertIn(answer.status_code, (403, 404))
        self.assertIsNone(Lead.objects.get(pk=leads[self.team_a].pk).deal_id)
        theirs.delete(), pipeline.stages.all().delete(), pipeline.delete()
        for tenant, project in ((self.team_b, self.team_b_project), (self.team_a, self.team_a_project), (self.team_a, self.team_b_project),
                                (self.team_b, self.team_a_project)):
            self.assertIn(mark(self.team_a_staff, tenant, project, foreign).status_code, (403, 404))
            self.assertIn(convert(self.team_a_staff, tenant, project, foreign).status_code, (403, 404))
        self.assertIn(mark(self.owner, self.team_a, self.team_a_project, foreign).status_code, (403, 404))
        self.assertIn(convert(self.owner, self.team_a, self.team_a_project, foreign).status_code, (403, 404))
        foreign.refresh_from_db()
        self.assertEqual((foreign.status, foreign.version), (leads[self.team_b].status, 1))
        self.assertEqual(mark(self.owner, self.team_b, self.team_b_project, foreign).status_code, 200)

    def test_a_write_to_the_other_organizations_record_changes_nothing(self):
        # The route matrix above asks with GET, which a write route refuses for everybody. These are real commands.
        person = self.records[self.team_b]
        presence = "/apix/crm/tenants/{t}/projects/{p}/directory/contact/{r}/presence/"
        for tenant, project in ((self.team_b, self.team_b_project), (self.team_a, self.team_a_project), (self.team_a, self.team_b_project)):
            answer = self.client.post(presence.format(t=tenant, p=project.pk, r=person.id), {"commandId": str(uuid4()), "present": False},
                                      content_type="application/json", HTTP_HOST="localhost",
                                      HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.team_a_staff)}")
            self.assertIn(answer.status_code, (403, 404), answer.content)
        listed = self.get(self.owner, f"/apix/crm/tenants/{self.team_b}/projects/{self.team_b_project.pk}/directory/contact/")
        self.assertEqual([r["id"] for r in listed.json()["records"]], [str(person.id)])

    def test_the_project_list_follows_the_rights_of_each_organization_and_a_lost_membership(self):
        def names():
            return [row["name"] for row in self.get(self.owner, "/cfg/accounts/workspace/").json().get("projects", [])]
        self.assertEqual(names(), ["Team A", "Team B"])
        # The right to the directory in one organization only: the other one's project opens nothing, so it is not listed.
        ProjectAccess.objects.filter(membership__user=self.owner, project=self.team_b_project).update(**{n: False for n in OWNER_GRANTS})
        self.assertEqual(names(), ["Team A"])
        Membership.objects.filter(user=self.owner, tenant_id=self.team_a).update(enabled=False)
        self.assertEqual(names(), [])

    def test_the_owner_of_both_sees_each_record_only_under_its_own_organization(self):
        directory = "/apix/crm/tenants/{t}/projects/{p}/directory/contact/"
        for tenant, project, other in ((self.team_a, self.team_a_project, self.team_b),
                                       (self.team_b, self.team_b_project, self.team_a)):
            own = self.get(self.owner, directory.format(t=tenant, p=project.pk))
            self.assertEqual(own.status_code, 200, own.content)
            ids = [r["id"] for r in own.json()["records"]]
            self.assertEqual(ids, [str(self.records[tenant].id)])
            crossed = self.get(self.owner, directory.format(t=other, p=project.pk))
            self.assertGreaterEqual(crossed.status_code, 400)
            detail = self.get(self.owner, directory.format(t=tenant, p=project.pk) + f"{self.records[other].id}/")
            self.assertGreaterEqual(detail.status_code, 400)

    def test_the_workspace_endpoint_lists_organizations_and_names_a_projects_organization(self):
        both = self.get(self.owner, "/cfg/accounts/workspace/")
        self.assertEqual(both.status_code, 200, both.content)
        body = both.json()
        self.assertIsNone(body["tenantId"])
        self.assertEqual({(o["tenantId"], o["name"]) for o in body["organizations"]},
                         {(str(self.team_a), "Team A"), (str(self.team_b), "Team B")})
        # The answer names the consumer this composition installs (none in core, `realty` or `saas` in theirs).
        installed = {c.consumer_id for c in apps.get_app_configs() if hasattr(c, "consumer_id")}
        self.assertEqual(body["consumer"] and body["consumer"]["id"], next(iter(installed), None))
        one = self.get(self.team_a_staff, "/cfg/accounts/workspace/").json()
        self.assertEqual(one["tenantId"], str(self.team_a))
        page = self.get(self.owner, f"/cfg/accounts/workspace/projects/{self.team_b_project.pk}/")
        self.assertEqual(page.json()["tenantId"], str(self.team_b))
        self.assertEqual(self.get(self.team_a_staff,
                                  f"/cfg/accounts/workspace/projects/{self.team_b_project.pk}/").status_code, 403)
        self.assertEqual(self.get(self.owner, f"/cfg/accounts/workspace/projects/{uuid4()}/").status_code, 403)
        self.assertEqual(self.get(self.owner, "/cfg/accounts/workspace/?project=x").status_code, 403)
        nobody = get_user_model().objects.create_user(email="nobody@example.invalid", password=None)
        self.assertEqual(self.get(nobody, "/cfg/accounts/workspace/").status_code, 403)

    def switchable(self, user):
        body = self.get(user, "/cfg/accounts/workspace/").json()
        return [(p["tenantId"], p["name"], p["mail"], p["sales"]) for p in body["projects"]], body["projectsTruncated"]

    def test_the_workspace_endpoint_lists_only_the_projects_a_person_may_open(self):
        a, b = (str(self.team_a), "Team A", False), (str(self.team_b), "Team B", False)
        access = ProjectAccess.objects.filter(membership__user=self.owner)
        sales = {str(x.project.tenant_id): x.sales_read for x in access.select_related("project")}
        self.assertEqual(self.switchable(self.owner), ([(*a, sales[a[0]]), (*b, sales[b[0]])], False))
        rows, _ = self.switchable(self.team_a_staff)
        self.assertEqual([r[:3] for r in rows], [a], "a member of one company never sees the other's project")
        page = self.get(self.owner, f"/cfg/accounts/workspace/projects/{self.team_b_project.pk}/").json()
        self.assertNotIn("projects", page, "a project page asks for its own organization only")

        grant = access.get(project=self.team_a_project)
        for value in (True, False):
            ProjectAccess.objects.filter(pk=grant.pk).update(sales_read=value, **({} if value else {"sales_change": False, "sales_final": False, "sales_private": False}))
            self.assertEqual(self.switchable(self.owner)[0][0], (*a, value))
        ProjectAccess.objects.filter(pk=grant.pk).update(**{name: False for name in OWNER_GRANTS})
        self.assertEqual([r[0] for r in self.switchable(self.owner)[0]], [b[0]], "a right that was taken away")
        Project.objects.filter(pk=self.team_b_project.pk).update(enabled=False)
        self.assertEqual(self.switchable(self.owner), ([], False))

    def test_the_project_list_has_a_limit_and_says_so(self):
        from cmdop_crm.crm.apps.inquiry_contacts.workspace import list_member_projects
        provision_organization(name="Team A", owner_user_id=self.owner.pk, projects=["Team A", "Another", "Third"])
        ask = lambda limit: list_member_projects(user_id=self.owner.pk, tenant_ids=[self.team_a, self.team_b], limit=limit)  # noqa: E731
        self.assertEqual(([r["name"] for r in ask(4)[0]], ask(4)[1]), (["Another", "Team A", "Third", "Team B"], False))
        self.assertEqual(([r["name"] for r in ask(3)[0]], ask(3)[1]), (["Another", "Team A", "Third"], True))
        self.assertEqual(([r["name"] for r in ask(2)[0]], ask(2)[1]), (["Another", "Team A"], True))
