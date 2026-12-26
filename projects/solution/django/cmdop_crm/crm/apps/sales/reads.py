"""Scoped sales reads: the lead queue and record, the pipeline board with its forecast, the deal.

Every read runs the current `sales_read` grant inside the query; no grant reads as AccessUnavailable.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.db.models import Count, DateField, Exists, F, OuterRef, Q, Value
from django.db.models.functions import Coalesce

from cmdop_crm.access.sales import sales_grants
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _require

from cmdop_crm.crm.apps.contacts.models import ContactRestriction

from . import history
from .models import (Brand, Deal, DealParticipant, FieldChange, FieldChoice, Lead, LeadSource, Pipeline,
                     SchemaChange, Stage, StageChange)
from .services import LEAD_STATUSES, _models_on_primary, asked_not_to_be_contacted, lead_people, open_deal_of

BOARD_STAGE_LIMIT = 25
DEAL_TABLE_LIMIT = 50
DEAL_SEARCH_MAX = 100
_NO_FOLLOW_UP = date(9999, 12, 31)
# A table cell shows the start of a long text; the deal page has the whole of it.
TABLE_TEXT = 500


def _cell(text):
    return text if len(text) <= TABLE_TEXT else text[:TABLE_TEXT - 1].rstrip() + "…"


@dataclass(frozen=True, slots=True)
class SalesAccess:
    read: bool
    change: bool
    final: bool
    viewer_id: str
    tenant_id: UUID
    project_id: UUID
    access_revision: str


@dataclass(frozen=True, slots=True)
class LeadCard:
    id: UUID
    name: str
    status: str
    received_at: datetime
    source: str
    form: str
    intake_email: str
    contact_id: UUID | None
    deal_id: UUID | None
    version: int


@dataclass(frozen=True, slots=True)
class OpenDeal:
    id: UUID
    name: str
    stage: str


@dataclass(frozen=True, slots=True)
class LeadMatch:
    contact_id: UUID
    name: str
    by: str  # email or phone
    present: bool  # False: removed from People, comes back when chosen
    open_deal: OpenDeal | None  # their newest open deal, which this inquiry may join


@dataclass(frozen=True, slots=True)
class PipelineStart:
    key: str
    name: str
    first_stage: str


@dataclass(frozen=True, slots=True)
class LeadDetail:
    card: LeadCard
    intake_phone: str
    intake_company: str
    message: str
    ad_consent: bool | None
    next_step_on: date | None
    contact_channel: str
    contact_handle: str
    details: dict
    reply_subject: str
    reply_text: str
    reply_author: str
    reply_prepared_at: datetime | None
    do_not_contact: bool
    # What "Add to CRM" may offer: somebody with this address, and where a new deal starts. None and [] once there is a deal.
    match: LeadMatch | None
    pipelines: list


@dataclass(frozen=True, slots=True)
class DealCard:
    id: UUID
    name: str
    stage: str
    budget_band: str
    close_probability: int | None
    next_follow_up_on: date | None
    version: int


@dataclass(frozen=True, slots=True)
class BoardStage:
    key: str
    name: str
    outcome: str
    weight: int
    count: int
    with_budget: int
    deals: list
    truncated: bool


@dataclass(frozen=True, slots=True)
class Board:
    pipeline: str
    pipelines: list
    stages: list


@dataclass(frozen=True, slots=True)
class Participant:
    contact_id: UUID
    name: str
    role: str


@dataclass(frozen=True, slots=True)
class StageEvent:
    id: UUID | int
    from_stage: str | None
    to_stage: str
    evidence: str
    at: datetime
    reverses: int | None


@dataclass(frozen=True, slots=True)
class DealDetail:
    card: DealCard
    pipeline: str
    outcome: str
    next_step: str
    stage_evidence: str
    closing_on: date | None
    on_hold_until: date | None
    product: list
    area: str
    probability_reason: str
    participants: list
    history: list
    lead_ids: list


def _scope(actor_id, tenant_id, project_id):
    _models_on_primary()
    return sales_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)


def get_sales_access(*, actor_id, tenant_id, project_id):
    """For UI affordances only; every command re-checks its own grant under lock.

    The viewer, the scope and a digest of the account, the policy and the grant let the Web see that nothing changed
    while it read Sales. It needs no mailbox: a business may work with leads before its mail is connected.
    """
    grant = _scope(actor_id, tenant_id, project_id).values(
        "pk", "sales_change", "sales_final", "sales_private", "membership__user_id", "membership__user__updated_at",
        "membership__user__tokens_valid_after", "project__tenant__policy_generation").first()
    if grant is None:
        raise AccessUnavailable()
    revision = sha256(dumps(["sales-v1", str(tenant_id), str(project_id), *(str(v) for v in grant.values())]).encode())
    return SalesAccess(True, grant["sales_change"], grant["sales_final"], str(actor_id), tenant_id, project_id,
                       revision.hexdigest())


def _lead_card(lead):
    binding = lead.contact_binding
    return LeadCard(lead.pk, lead.name, lead.status, lead.received_at, lead.source, lead.form, lead.intake_email,
                    binding.contact_id if binding else None, lead.deal_id, lead.version)


def _leads(actor_id, tenant_id, project_id):
    return Lead.objects.using(ALIAS).filter(
        Exists(_scope(actor_id, tenant_id, project_id)), project_id=project_id, tenant_id=tenant_id, erased_at__isnull=True,
    ).select_related("contact_binding")


def list_leads(*, actor_id, tenant_id, project_id, status=None, limit=50, after_id=None):
    """Newest first, keyset on (received_at, id) through the last lead of the previous page. Spam is listed only when asked for."""
    if (status is not None and status not in LEAD_STATUSES) or type(limit) is not int or not 1 <= limit <= 100 \
            or (after_id is not None and not isinstance(after_id, UUID)):
        raise ValueError("Invalid lead page.")
    rows = _leads(actor_id, tenant_id, project_id)
    if status is not None:
        rows = rows.filter(status=status)
    else:
        rows = rows.exclude(status="spam")
    if after_id is not None:
        last = _require(rows.filter(pk=after_id).values("received_at").first())
        rows = rows.filter(Q(received_at__lt=last["received_at"]) | Q(received_at=last["received_at"], id__lt=after_id))
    cards = [_lead_card(x) for x in rows.order_by("-received_at", "-id")[:limit]]
    if not cards and not _scope(actor_id, tenant_id, project_id).exists():
        raise AccessUnavailable()
    return cards


def _plan(lead):
    if lead.deal_id is not None or lead.status == "converted":
        return None, []
    person = next(iter(lead_people(lead)), None)
    deal = open_deal_of(lead, person.contact_id) if person else None
    match = LeadMatch(person.contact_id, person.contact.name, person.found_by, person.enabled,
                      OpenDeal(deal.pk, deal.name, deal.stage.name) if deal else None) if person else None
    starts = {}
    for stage in Stage.objects.using(ALIAS).filter(
            pipeline__project_id=lead.project_id, pipeline__tenant_id=lead.tenant_id, pipeline__enabled=True, archived=False,
            outcome=Stage.Outcome.OPEN).select_related("pipeline").order_by("pipeline__position", "pipeline__key", "position"):
        starts.setdefault(stage.pipeline_id, PipelineStart(stage.pipeline.key, stage.pipeline.name, stage.name))
    return match, list(starts.values())


def get_lead(*, actor_id, tenant_id, project_id, lead_id):
    lead = _require(_leads(actor_id, tenant_id, project_id).filter(pk=lead_id).first())
    return LeadDetail(_lead_card(lead), lead.intake_phone, lead.intake_company, lead.message, lead.ad_consent,
                      lead.next_step_on, lead.contact_channel, lead.contact_handle, lead.details, lead.reply_subject,
                      lead.reply_text, lead.reply_author, lead.reply_prepared_at, asked_not_to_be_contacted(lead), *_plan(lead))


def _deal_card(deal):
    return DealCard(deal.pk, deal.name, deal.stage.key, deal.budget_band, deal.close_probability,
                    deal.next_follow_up_on, deal.version)


def get_board(*, actor_id, tenant_id, project_id, pipeline_key=None):
    """One pipeline by stage, with each stage's forecast inputs. A stage lists at most BOARD_STAGE_LIMIT deals."""
    grants = _scope(actor_id, tenant_id, project_id)
    if not grants.exists():
        raise AccessUnavailable()
    pipelines = list(Pipeline.objects.using(ALIAS).filter(project_id=project_id, tenant_id=tenant_id, enabled=True)
                     .order_by("position", "key"))
    if not pipelines:
        return Board("", [], [])
    pipeline = next((p for p in pipelines if p.key == pipeline_key), None) if pipeline_key else pipelines[0]
    pipeline = _require(pipeline)
    counts = {row["stage_id"]: row for row in Deal.objects.using(ALIAS).filter(pipeline=pipeline).values("stage_id")
              .annotate(n=Count("id"), budget=Count("id", filter=~Q(budget_band="")))}
    stages = []
    for stage in Stage.objects.using(ALIAS).filter(pipeline=pipeline, archived=False).order_by("position", "key"):
        deals = list(Deal.objects.using(ALIAS).filter(pipeline=pipeline, stage=stage).select_related("stage")
                     .order_by("next_follow_up_on", "id")[:BOARD_STAGE_LIMIT + 1])
        row = counts.get(stage.pk, {"n": 0, "budget": 0})
        stages.append(BoardStage(stage.key, stage.name, stage.outcome, stage.weight, row["n"], row["budget"],
                                 [_deal_card(d) for d in deals[:BOARD_STAGE_LIMIT]], len(deals) > BOARD_STAGE_LIMIT))
    return Board(pipeline.key, [(p.key, p.name) for p in pipelines], stages)


@dataclass(frozen=True, slots=True)
class DealTableRow:
    id: UUID
    name: str
    stage: str
    budget_band: str
    close_probability: int | None
    probability_reason: str
    next_follow_up_on: date | None
    closing_on: date | None
    on_hold_until: date | None
    area: str
    product: list
    next_step: str
    version: int


@dataclass(frozen=True, slots=True)
class DealTable:
    pipeline: str
    total: int
    deals: list
    next_cursor: UUID | None


def list_deals(*, actor_id, tenant_id, project_id, pipeline_key=None, query="", outcome="open",
               limit=DEAL_TABLE_LIMIT, after_id=None):
    """The deals table: one pipeline's deals with their table columns.

    Open stages or all; search by words over the name, area, budget band and active participants' names (every word
    must match). Ordered by next follow-up (none last), keyset on (follow-up, id); `total` counts the whole match.
    Next step and the probability reason are cut to TABLE_TEXT characters, so a page stays small.
    """
    if outcome not in ("open", "all") or type(limit) is not int or not 1 <= limit <= DEAL_TABLE_LIMIT \
            or not isinstance(query, str) or len(query) > DEAL_SEARCH_MAX or not query.isprintable() \
            or (after_id is not None and not isinstance(after_id, UUID)):
        raise ValueError("Invalid deal page.")
    if not _scope(actor_id, tenant_id, project_id).exists():
        raise AccessUnavailable()
    pipelines = list(Pipeline.objects.using(ALIAS).filter(project_id=project_id, tenant_id=tenant_id, enabled=True)
                     .order_by("position", "key"))
    if not pipelines:
        if pipeline_key:
            raise AccessUnavailable()
        return DealTable("", 0, [], None)
    pipeline = _require(next((p for p in pipelines if p.key == pipeline_key), None) if pipeline_key else pipelines[0])
    rows = Deal.objects.using(ALIAS).filter(pipeline=pipeline, project_id=project_id, tenant_id=tenant_id) \
        .select_related("stage").annotate(due=Coalesce("next_follow_up_on", Value(_NO_FOLLOW_UP, output_field=DateField())))
    if outcome == "open":
        rows = rows.filter(stage__outcome=Stage.Outcome.OPEN)
    for word in query.split():
        named = DealParticipant.objects.using(ALIAS).filter(deal=OuterRef("pk"), active=True,
                                                             contact_binding__contact__name__icontains=word)
        rows = rows.filter(Q(name__icontains=word) | Q(area__icontains=word) | Q(budget_band__icontains=word)
                           | Exists(named))
    total = rows.count()
    if after_id is not None:
        last = _require(rows.filter(pk=after_id).values("due").first())
        rows = rows.filter(Q(due__gt=last["due"]) | Q(due=last["due"], id__gt=after_id))
    page = list(rows.order_by("due", "id")[:limit + 1])
    deals = [DealTableRow(d.pk, d.name, d.stage.key, d.budget_band, d.close_probability, _cell(d.probability_reason),
                          d.next_follow_up_on, d.closing_on, d.on_hold_until, d.area,
                          [x for x in d.product if isinstance(x, str)] if isinstance(d.product, list) else [],
                          _cell(d.next_step), d.version) for d in page[:limit]]
    return DealTable(pipeline.key, total, deals, deals[-1].id if len(page) > limit else None)


def get_deal_detail(*, actor_id, tenant_id, project_id, deal_id):
    deal = _require(Deal.objects.using(ALIAS).filter(
        Exists(_scope(actor_id, tenant_id, project_id)), pk=deal_id, project_id=project_id, tenant_id=tenant_id,
    ).select_related("pipeline", "stage").first())
    participants = [Participant(p.contact_binding.contact_id, p.contact_binding.contact.name, p.role)
                    for p in DealParticipant.objects.using(ALIAS).filter(deal=deal, active=True)
                    .select_related("contact_binding__contact").order_by("role", "id")]
    history = [StageEvent(c.pk, c.from_stage.key if c.from_stage else None, c.to_stage.key, c.evidence, c.created_at,
                          c.reverses_id)
               for c in StageChange.objects.using(ALIAS).filter(deal=deal).select_related("from_stage", "to_stage")
               .order_by("-created_at", "-id")[:50]]
    leads = list(deal.leads.using(ALIAS).order_by("received_at").values_list("id", flat=True))
    return DealDetail(_deal_card(deal), deal.pipeline.key, deal.stage.outcome, deal.next_step, deal.stage_evidence,
                      deal.closing_on, deal.on_hold_until, list(deal.product), deal.area, deal.probability_reason,
                      participants, history, leads)


FOLLOW_UP_LIMIT = 200


@dataclass(frozen=True, slots=True)
class FollowUp:
    deal_id: UUID
    deal_name: str
    contact_id: UUID | None
    contact_name: str | None
    pipeline: str
    stage: str
    due_on: date
    version: int
    reason: str = ""  # a dated touch after closing ("anniversary", "referral_ask"); blank for the gap rule


@dataclass(frozen=True, slots=True)
class FollowUpPage:
    items: list
    truncated: bool


def list_follow_ups(*, actor_id, tenant_id, project_id, limit=FOLLOW_UP_LIMIT):
    """Deals with a next follow-up day, earliest first: the `followup` source of the desk.

    A won or lost deal owes nothing unless its stage has a follow-up rule (for example sold or expired), and a
    deal without a day is no follow-up, so neither is a missing row. A deal whose client must not be contacted or
    followed up is left out: a blocked restriction stops everything.
    Reads no clock: the host compares `due_on` with its own today. `truncated` is set past `limit`.
    """
    if type(limit) is not int or not 1 <= limit <= FOLLOW_UP_LIMIT:
        raise ValueError("Invalid follow-up page.")
    grants = _scope(actor_id, tenant_id, project_id)
    if not grants.exists():
        raise AccessUnavailable()
    deals = list(Deal.objects.using(ALIAS).filter(
        Exists(grants), Q(stage__outcome=Stage.Outcome.OPEN) | Q(stage__follow_up_every__isnull=False)
        | ~Q(stage__follow_up_days=[]) | ~Q(stage__follow_up_dates=[]), project_id=project_id, tenant_id=tenant_id, next_follow_up_on__isnull=False,
    ).exclude(Exists(DealParticipant.objects.using(ALIAS).filter(
        deal=OuterRef("pk"), active=True, role=DealParticipant.Role.CLIENT,
        contact_binding__contact__in=ContactRestriction.objects.using(ALIAS).filter(
            blocked=True).values("contact_id")))).select_related("pipeline", "stage").order_by("next_follow_up_on", "id")[:limit + 1])
    shown = deals[:limit]
    clients = {}
    for row in DealParticipant.objects.using(ALIAS).filter(
            deal_id__in=[d.pk for d in shown], active=True, role=DealParticipant.Role.CLIENT,
    ).select_related("contact_binding__contact").order_by("deal_id", "id"):
        clients.setdefault(row.deal_id, row.contact_binding)
    items = []
    for deal in shown:
        client = clients.get(deal.pk)
        items.append(FollowUp(deal.pk, deal.name, client.contact_id if client else None,
                              client.contact.name if client else None, deal.pipeline.key, deal.stage.key,
                              deal.next_follow_up_on, deal.version, deal.next_follow_up_reason))
    return FollowUpPage(items, len(deals) > limit)


CONTACT_TYPE_RANK = {Stage.ContactType.LEAD: 1, Stage.ContactType.PROSPECT: 2, Stage.ContactType.CLIENT: 3}
CONTACT_TYPE_LIMIT = 200


def contact_sales_types(*, actor_id, tenant_id, project_id, contact_ids):
    """Each person's sales type, worked out, never typed.

    A person is the client on their opportunities; the type is the highest one any of those opportunities has ever
    reached (its current stage and every stage in its history), so a lost deal keeps what the person became. Stages
    with no `contact_type` earn nothing; a person with no typed stage is absent. Professional types (lawyer, banker)
    are a separate fact of the contact and are not computed here.
    """
    ids = list(dict.fromkeys(contact_ids))
    if len(ids) > CONTACT_TYPE_LIMIT or any(not isinstance(i, UUID) for i in ids):
        raise ValueError("Invalid contact list.")
    grants = _scope(actor_id, tenant_id, project_id)
    if not grants.exists():
        raise AccessUnavailable()
    if not ids:
        return {}
    deals_of = {}
    for deal_id, contact_id in DealParticipant.objects.using(ALIAS).filter(
            Exists(grants), project_id=project_id, deal__tenant_id=tenant_id, active=True,
            role=DealParticipant.Role.CLIENT, contact_binding__contact_id__in=ids,
    ).values_list("deal_id", "contact_binding__contact_id"):
        deals_of.setdefault(contact_id, set()).add(deal_id)
    deal_ids = set().union(*deals_of.values()) if deals_of else set()
    reached = {}
    for deal_id, stage_id in Deal.objects.using(ALIAS).filter(pk__in=deal_ids).values_list("id", "stage_id"):
        reached.setdefault(deal_id, set()).add(stage_id)
    for deal_id, to_id, from_id in StageChange.objects.using(ALIAS).filter(deal_id__in=deal_ids).values_list(
            "deal_id", "to_stage_id", "from_stage_id"):
        reached.setdefault(deal_id, set()).update(s for s in (to_id, from_id) if s is not None)
    stage_ids = set().union(*reached.values()) if reached else set()
    typed = dict(Stage.objects.using(ALIAS).filter(pk__in=stage_ids).exclude(contact_type="")
                 .values_list("id", "contact_type"))
    types = {}
    for contact_id, deal_set in deals_of.items():
        earned = [typed[s] for d in deal_set for s in reached.get(d, ()) if s in typed]
        if earned:
            types[contact_id] = max(earned, key=CONTACT_TYPE_RANK.__getitem__)
    return types


HELD_LIMIT = 100


@dataclass(frozen=True, slots=True)
class HeldLead:
    card: LeadCard
    reason: str  # unknown_source, no_contact_details, several_matches, possible_duplicate
    source: str  # the raw source as it came in: the best guess to show beside an unknown one
    candidate_contact_id: UUID | None  # the person a possible duplicate may be


def list_held_leads(*, actor_id, tenant_id, project_id, limit=HELD_LIMIT):
    """The list of held leads: leads the engine would not place, newest first, with why.

    A lead leaves the list once the owner deals with it (converted or spam). `truncated` is set past `limit`.
    """
    if type(limit) is not int or not 1 <= limit <= HELD_LIMIT:
        raise ValueError("Invalid held page.")
    if not _scope(actor_id, tenant_id, project_id).exists():
        raise AccessUnavailable()
    rows = list(_leads(actor_id, tenant_id, project_id).filter(admission="held").exclude(
        status__in=("converted", "spam")).select_related("match_binding").order_by("-received_at", "-id")[:limit + 1])
    return [HeldLead(_lead_card(lead), lead.admission_reason, lead.source,
                     lead.match_binding.contact_id if lead.match_binding else None) for lead in rows[:limit]], \
        len(rows) > limit


BRIEF_LIMIT = 100
REVIEW_BELOW = 60


def list_new_leads(*, actor_id, tenant_id, project_id, since, limit=BRIEF_LIMIT):
    """New, unheld leads received on or after the calendar day `since`, oldest first (the morning brief).

    Held leads are the brief's own section. `since` comes from the host: this read compares no clock.
    """
    if type(since) is not date or type(limit) is not int or not 1 <= limit <= BRIEF_LIMIT:
        raise ValueError("Invalid new-lead page.")
    if not _scope(actor_id, tenant_id, project_id).exists():
        raise AccessUnavailable()
    rows = list(_leads(actor_id, tenant_id, project_id).filter(status="new", received_at__date__gte=since).exclude(
        admission="held").order_by("received_at", "id")[:limit + 1])
    return [_lead_card(lead) for lead in rows[:limit]], len(rows) > limit


@dataclass(frozen=True, slots=True)
class ReviewDeal:
    deal_id: UUID
    deal_name: str
    pipeline: str
    stage: str
    close_probability: int | None
    probability_reason: str
    unanswered_follow_ups: int
    next_follow_up_on: date | None


def list_review_deals(*, actor_id, tenant_id, project_id, below=REVIEW_BELOW, limit=BRIEF_LIMIT):
    """Open deals under a close probability, or with none yet, lowest first: a weekly review."""
    if type(below) is not int or not 1 <= below <= 100 or type(limit) is not int or not 1 <= limit <= BRIEF_LIMIT:
        raise ValueError("Invalid review page.")
    grants = _scope(actor_id, tenant_id, project_id)
    if not grants.exists():
        raise AccessUnavailable()
    rows = list(Deal.objects.using(ALIAS).filter(
        Exists(grants), Q(close_probability__lt=below) | Q(close_probability__isnull=True),
        project_id=project_id, tenant_id=tenant_id, stage__outcome=Stage.Outcome.OPEN,
    ).select_related("pipeline", "stage").order_by(F("close_probability").asc(nulls_first=True), "id")[:limit + 1])
    return [ReviewDeal(d.pk, d.name, d.pipeline.key, d.stage.key, d.close_probability, d.probability_reason,
                       d.unanswered_follow_ups, d.next_follow_up_on) for d in rows[:limit]], len(rows) > limit


HISTORY_LIMIT = 100


@dataclass(frozen=True, slots=True)
class FieldChangeRow:
    id: int
    actor_id: UUID | int
    at: datetime
    changes: dict  # {field: [before, after]}, JSON form
    reverses_id: int | None
    undone: bool


def list_field_changes(*, actor_id, tenant_id, project_id, deal_id=None, lead_id=None, limit=HISTORY_LIMIT):
    """A deal's or a lead's history, newest first: who or what changed which field, when, and from what."""
    if (deal_id is None) == (lead_id is None) or type(limit) is not int or not 1 <= limit <= HISTORY_LIMIT:
        raise ValueError("Invalid history page.")
    grants = _scope(actor_id, tenant_id, project_id)
    if not grants.exists():
        raise AccessUnavailable()
    if deal_id is not None:
        _require(Deal.objects.using(ALIAS).filter(pk=deal_id, project_id=project_id, tenant_id=tenant_id).exists()
                 or None)
    else:
        _require(Lead.objects.using(ALIAS).filter(pk=lead_id, project_id=project_id, tenant_id=tenant_id).exists()
                 or None)
    rows = list(FieldChange.objects.using(ALIAS).filter(
        project_id=project_id, **({"deal_id": deal_id} if deal_id is not None else {"lead_id": lead_id}),
    ).annotate(undone=Exists(FieldChange.objects.using(ALIAS).filter(reverses=OuterRef("pk"))))
        .order_by("-created_at", "-id")[:limit + 1])
    private = grants.filter(sales_private=True).exists()
    return [FieldChangeRow(r.pk, r.actor_id, r.created_at, history.redact(r.changes, private), r.reverses_id,
                           r.undone) for r in rows[:limit]], len(rows) > limit


@dataclass(frozen=True, slots=True)
class DealPrivate:
    deal_id: UUID
    commission: Decimal | None
    fees: Decimal | None
    money_currency: str
    private_notes: str
    version: int


def get_deal_private(*, actor_id, tenant_id, project_id, deal_id):
    """The owner's private fields of one deal: only under `sales_private`; refused, not blanked, otherwise."""
    grants = _scope(actor_id, tenant_id, project_id).filter(sales_private=True)
    deal = _require(Deal.objects.using(ALIAS).filter(Exists(grants), pk=deal_id, project_id=project_id,
                                                     tenant_id=tenant_id).first())
    return DealPrivate(deal.pk, deal.commission, deal.fees, deal.money_currency, deal.private_notes, deal.version)


@dataclass(frozen=True, slots=True)
class SchemaStage:
    key: str
    name: str
    position: int
    outcome: str
    weight: int
    owner_only: bool
    contact_type: str
    follow_up_days: list
    follow_up_every: int | None
    archived: bool
    deals: int
    after_sent: str = ""
    after_reply: str = ""
    follow_up_dates: list = ()


@dataclass(frozen=True, slots=True)
class SchemaPipeline:
    key: str
    name: str
    follow_up_bands: list
    stages: list


@dataclass(frozen=True, slots=True)
class SchemaChoice:
    field: str
    key: str
    label: str
    position: int
    enabled: bool


@dataclass(frozen=True, slots=True)
class SchemaBrand:
    key: str
    name: str
    sending_address: str


@dataclass(frozen=True, slots=True)
class SchemaSource:
    key: str
    name: str
    position: int
    brand: str | None
    sender: str
    replies: str
    bcc: str
    reply_standard: str
    autopilot: bool
    enabled: bool
    excluded_markets: list
    pipeline_key: str


@dataclass(frozen=True, slots=True)
class SchemaChangeRow:
    """One configuration change for the Settings history: what changed, by whom and through what."""
    id: int
    at: datetime
    actor_id: UUID | int
    who: str
    by: str  # "person": someone in the CRM; "configuration": `manage.py configure`; "service": another service account
    subject: str  # "stage", "pipeline", "choice", "brand" or "source"
    key: str  # the row as the configuration names it: "pipeline/stage", "field/key", or the key
    created: bool
    changes: dict  # {field: [before, after]}
    reverses_id: int | None
    undone: bool


@dataclass(frozen=True, slots=True)
class Schema:
    pipelines: list
    choices: list
    changes: list  # SchemaChangeRow, newest first
    brands: list = ()
    sources: list = ()


_SUBJECTS = {"Stage": "stage", "Pipeline": "pipeline", "FieldChoice": "choice", "Brand": "brand",
             "LeadSource": "source"}
_SERVICE_DOMAIN = "@service.invalid"


def _who(user):
    email = user.email or ""
    if email.endswith(_SERVICE_DOMAIN):
        if email.startswith("config+"):
            return "The configuration file", "configuration"
        return email.split("+", 1)[0].capitalize() + " service", "service"
    return (user.get_full_name() or email), "person"


def _change_keys(project_id, rows):
    """The configuration's name for each changed row, looked up once per kind of row."""
    wanted = {}
    for r in rows:
        wanted.setdefault(r.model.rsplit(".", 1)[-1], set()).add(r.row)
    names = {}
    for model, pks in wanted.items():
        if model == "Stage":
            found = {str(s.pk): f"{s.pipeline.key}/{s.key}" for s in Stage.objects.using(ALIAS).select_related(
                "pipeline").filter(pipeline__project_id=project_id, pk__in=pks)}
        elif model == "FieldChoice":
            found = {str(c.pk): f"{c.field}/{c.key}" for c in FieldChoice.objects.using(ALIAS).filter(
                project_id=project_id, pk__in=pks)}
        elif model in ("Pipeline", "Brand", "LeadSource"):
            cls = {"Pipeline": Pipeline, "Brand": Brand, "LeadSource": LeadSource}[model]
            found = {str(pk): key for pk, key in cls.objects.using(ALIAS).filter(
                project_id=project_id, pk__in=pks).values_list("pk", "key")}
        else:
            found = {}
        names[model] = found
    return names


def read_schema(*, actor_id, tenant_id, project_id, history_limit=50):
    """The deployment's configuration as Settings shows it: stages with their settings and deal counts,
    archived ones included; the field choices, retired ones included; brands and lead sources; and the latest
    configuration changes with who made them and whether by hand or through the configuration file. Read only:
    configuration is changed with `manage.py configure`."""
    if type(history_limit) is not int or not 1 <= history_limit <= 100:
        raise ValueError("Invalid history size.")
    if not _scope(actor_id, tenant_id, project_id).exists():
        raise AccessUnavailable()
    counts = dict(Deal.objects.using(ALIAS).filter(project_id=project_id).values("stage_id")
                  .annotate(n=Count("id")).values_list("stage_id", "n"))
    pipelines = []
    for pipeline in Pipeline.objects.using(ALIAS).filter(project_id=project_id, project__tenant_id=tenant_id,
                                                         enabled=True).order_by("position", "key"):
        stages = [SchemaStage(s.key, s.name, s.position, s.outcome, s.weight, s.owner_only, s.contact_type,
                              s.follow_up_days, s.follow_up_every, s.archived, counts.get(s.pk, 0), s.after_sent,
                              s.after_reply, s.follow_up_dates)
                  for s in pipeline.stages.using(ALIAS).order_by("position", "key")]
        pipelines.append(SchemaPipeline(pipeline.key, pipeline.name, pipeline.follow_up_bands, stages))
    choices = [SchemaChoice(c.field, c.key, c.label, c.position, c.enabled)
               for c in FieldChoice.objects.using(ALIAS).filter(project_id=project_id).order_by("field", "position",
                                                                                                 "key")]
    brands = [SchemaBrand(b.key, b.name, b.sending_address)
              for b in Brand.objects.using(ALIAS).filter(project_id=project_id).order_by("key")]
    sources = [SchemaSource(s.key, s.name, s.position, s.brand.key if s.brand else None, s.sender, s.replies, s.bcc,
                            s.reply_standard, s.autopilot, s.enabled, s.excluded_markets, s.pipeline_key)
               for s in LeadSource.objects.using(ALIAS).select_related("brand").filter(project_id=project_id)
               .order_by("position", "key")]
    rows = list(SchemaChange.objects.using(ALIAS).select_related("actor").filter(project_id=project_id).annotate(
        undone=Exists(SchemaChange.objects.using(ALIAS).filter(reverses=OuterRef("pk")))).order_by("-id")
        [:history_limit])
    keys = _change_keys(project_id, rows)
    changes = []
    for r in rows:
        model = r.model.rsplit(".", 1)[-1]
        who, by = _who(r.actor)
        changes.append(SchemaChangeRow(r.pk, r.created_at, r.actor_id, who, by, _SUBJECTS.get(model, model.lower()),
                                       keys.get(model, {}).get(r.row, ""), r.created, r.changes, r.reverses_id,
                                       r.undone))
    return Schema(pipelines, choices, changes, brands, sources)
