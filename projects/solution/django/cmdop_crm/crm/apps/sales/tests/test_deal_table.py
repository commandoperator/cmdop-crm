"""The deals table: one pipeline's deals with search, paging and columns."""
from datetime import date
from uuid import uuid4

from django.apps import apps
from django.test import TestCase
from rest_framework_simplejwt.tokens import AccessToken

from unittest import SkipTest

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.sales.models import DealParticipant, Stage
from cmdop_crm.crm.apps.sales.reads import list_deals

from .test_services import SalesServiceFixture


class DealTableFixture(SalesServiceFixture):
    def setUp(self):
        super().setUp()
        self.won = Stage.objects.create(pipeline=self.buyers, key="closed", name="Closed", position=9,
                                        outcome=Stage.Outcome.WON, weight=100)
        self.harbor = self.deal(name="Harbor Court", stage=self.viewing, close_probability=72,
                                probability_reason="Pre-approved", closing_on=date(2027, 1, 30), area="North Bay",
                                next_follow_up_on=date(2026, 12, 18), budget_band="400-500k",
                                product=["Villa", 3], next_step="Second viewing")
        self.garden = self.deal(name="Garden Row", next_follow_up_on=date(2026, 12, 15))
        self.quiet = self.deal(name="Quiet Lane")
        self.done = self.deal(name="Sold flat", stage=self.won, next_follow_up_on=date(2026, 1, 1))
        self.cliff = self.deal(name="Cliffside", pipeline=self.sellers, stage=self.listed)
        self.elsewhere_deal = self.deal(name="Other project", project=self.sibling, pipeline=self.other_buyers,
                                        stage=self.other_new)
        self.lawyer = self.binding(self.project, "Ruth Moss")
        DealParticipant.objects.create(project=self.project, deal=self.harbor, contact_binding=self.lawyer,
                                       role="lawyer")
        DealParticipant.objects.create(project=self.project, deal=self.garden, contact_binding=self.person,
                                       role="client", active=False)

    def table(self, **changes):
        return list_deals(**self.scope, **changes)


class DealTableReadTests(DealTableFixture, TestCase):
    def test_open_deals_of_the_first_pipeline_by_follow_up_with_columns(self):
        table = self.table()
        self.assertEqual((table.pipeline, table.total, table.next_cursor), ("buyers", 3, None))
        self.assertEqual([d.name for d in table.deals], ["Garden Row", "Harbor Court", "Quiet Lane"])
        harbor = table.deals[1]
        self.assertEqual((harbor.stage, harbor.close_probability, harbor.probability_reason, harbor.area,
                          harbor.product, harbor.next_step, harbor.closing_on),
                         ("viewing", 72, "Pre-approved", "North Bay", ["Villa"], "Second viewing", date(2027, 1, 30)))
        long = self.deal(name="Long note", next_step="word " * 300)
        cell = next(d for d in self.table().deals if d.id == long.pk)
        self.assertEqual((len(cell.next_step), cell.next_step[-1]), (500, "…"))
        long.delete()
        everything = self.table(outcome="all")
        self.assertEqual([d.name for d in everything.deals], ["Sold flat", "Garden Row", "Harbor Court", "Quiet Lane"])
        self.assertEqual([d.name for d in self.table(pipeline_key="sellers").deals], ["Cliffside"])

    def test_search_by_words_over_name_area_band_and_active_people(self):
        def names(q, **more):
            return [d.name for d in self.table(query=q, **more).deals]
        self.assertEqual(names("harbor"), ["Harbor Court"])
        self.assertEqual(names("north bay"), ["Harbor Court"])
        self.assertEqual(names("500k"), ["Harbor Court"])
        self.assertEqual(names("ruth"), ["Harbor Court"])
        # An inactive participant is not a match; every word must match.
        self.assertEqual(names("dakota"), [])
        self.assertEqual(names("harbor ruth"), ["Harbor Court"])
        self.assertEqual(names("harbor garden"), [])
        self.assertEqual(names("sold"), [])
        self.assertEqual(names("sold", outcome="all"), ["Sold flat"])

    def test_keyset_pages_keep_an_honest_total(self):
        first = self.table(limit=2)
        self.assertEqual(([d.name for d in first.deals], first.total), (["Garden Row", "Harbor Court"], 3))
        self.assertEqual(first.next_cursor, self.harbor.pk)
        second = self.table(limit=2, after_id=first.next_cursor)
        self.assertEqual(([d.name for d in second.deals], second.total, second.next_cursor), (["Quiet Lane"], 3, None))

    def test_refusals(self):
        for bad in ({"outcome": "won"}, {"limit": 0}, {"limit": 51}, {"query": "x" * 101}, {"query": "a\x00b"},
                    {"after_id": "not-a-uuid"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.table(**bad)
        with self.assertRaises(AccessUnavailable):
            self.table(pipeline_key="nope")
        with self.assertRaises(AccessUnavailable):
            self.table(after_id=self.elsewhere_deal.pk)
        with self.assertRaises(AccessUnavailable):
            self.table(after_id=uuid4())
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):
            self.table()


class DealTableHTTPTests(DealTableFixture, TestCase):
    def call(self, query="", token=True, project=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"} if token else {}
        url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}/sales/deals/{query}"
        response = self.client.get(url, HTTP_HOST="localhost", **headers)
        if response.status_code == 200:
            self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        return response

    def test_table_page(self):
        response = self.call("?q=harbor")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual((body["pipeline"], body["total"], body["nextCursor"]), ("buyers", 1, None))
        self.assertEqual(body["deals"][0] | {"id": None}, {
            "id": None, "name": "Harbor Court", "stage": "viewing", "budgetBand": "400-500k", "closeProbability": 72,
            "probabilityReason": "Pre-approved", "nextFollowUpOn": "2026-12-18", "closingOn": "2027-01-30",
            "onHoldUntil": None, "area": "North Bay", "product": ["Villa"], "nextStep": "Second viewing", "version": 1})
        paged = self.call("?limit=1&outcome=all").json()
        self.assertEqual((paged["total"], len(paged["deals"])), (4, 1))
        self.assertEqual(self.call(f"?limit=1&outcome=all&after={paged['nextCursor']}").json()["deals"][0]["name"],
                         "Garden Row")
        for query in ("?other=1", "?limit=01", "?limit=x", "?after=nope", "?q=a&q=b", "?outcome=won"):
            with self.subTest(query=query):
                self.assertEqual(self.call(query).status_code, 400)
        self.assertEqual(self.call("?pipeline=nope").status_code, 403)
        self.assertEqual(self.call(project=self.sibling).status_code, 403)
        self.assertIn(self.call(token=False).status_code, (401, 403))

    def test_the_candidate_is_not_in_the_published_schema(self):
        from drf_spectacular.generators import SchemaGenerator
        schema = SchemaGenerator().get_schema(request=None, public=True)
        paths = [p for p in schema["paths"] if p.endswith("/sales/deals/")]
        self.assertEqual(paths, [])
