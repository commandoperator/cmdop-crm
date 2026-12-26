"""Configuration by an agent, through one command.

The CRM shows its configuration; it has no forms for it. An agent edits the deployment's configuration document
(pipelines with their stages and follow-up bands, field choices, brands and lead sources), and `configure` compares it with the database, prints the plan,
and on `apply` runs the plan through the schema commands (schema.py) as the project's `config` service account.
So every change is a `SchemaChange` with its actor, before and after, and can be undone once like any other.

The document is the truth after the first apply: a stage or choice the document no longer names is archived or
retired, never deleted, and a stage with deals on it is not archived (the step is blocked, the rest applies). A row
whose latest change was made by someone else since (a person's own agent, an owner's undo) is drift: its step is
shown and skipped unless `overwrite` is given, so nobody's change is lost in silence.

The document governs what it names: a pipeline or a choice field it leaves out is left as it is, and so is a brand
or source field it leaves out (a source's wording, a brand's sending address). A brand is never removed; a source the
document leaves out is switched off. Pipelines new to
the document are created with their stages the way the consumer seed creates them.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from json import dumps
from uuid import UUID, uuid5

from django.contrib.auth import get_user_model
from django.db import transaction

from cmdop_crm.access.models import Membership, Project
from cmdop_crm.access.sales import set_sales_access
from cmdop_crm.access.services import ALIAS, _primary, _require, _tenant

from . import schema
from .models import CHOICE_FIELDS, Brand, Deal, FieldChoice, LeadSource, Pipeline, SchemaChange, Stage
from .services import configure_pipelines

SERVICE_DOMAIN = "service.invalid"
_STEPS = UUID("0c1f7b9e-52a4-4e1d-9a0b-6f3c2d8e7a15")
SOURCE_DEFAULTS = {"brand": "", "sender": "brand", "replies": "draft", "bcc": "", "reply_standard": "",
                   "autopilot": False, "enabled": True, "excluded_markets": [], "pipeline_key": ""}
DEFAULTS = {"weight": 0, "owner_only": False, "contact_type": "", "follow_up_days": [], "follow_up_every": None,
            "follow_up_dates": [], "outcome": "open", "archived": False, "after_sent": "", "after_reply": ""}


def _email(project_id):
    return f"config+{project_id}@{SERVICE_DOMAIN}"


def provision_config_actor(*, tenant_id, project_id):
    """Trusted provisioning: create or confirm the project's configuration account, with the owner's schema grant
    (`sales_final`) and nothing else that touches records. Idempotent."""
    _primary()
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        users = get_user_model().objects.db_manager(ALIAS)
        user = users.filter(email=_email(project.pk)).first()
        if user is None:
            user = users.create_user(email=_email(project.pk), password=None)
        Membership.objects.using(ALIAS).get_or_create(tenant=tenant, user=user, defaults=dict(enabled=True))
        set_sales_access(tenant_id=tenant_id, project_id=project_id, user_id=user.pk, read=True, change=True, final=True)
        return user.pk


def config_actor(project_id):
    user = get_user_model().objects.db_manager(ALIAS).filter(email=_email(project_id)).first()
    return _require(user).pk


@dataclass
class Step:
    """One schema command the plan would run. `drift` names who changed the row since; `blocked` why it cannot run."""
    op: str
    args: dict
    says: str
    drift: str = ""
    blocked: str = ""

    def line(self):
        mark = "BLOCKED" if self.blocked else "DRIFT" if self.drift else "apply"
        tail = f" ({self.blocked or self.drift})" if self.blocked or self.drift else ""
        return f"[{mark}] {self.says}{tail}"


@dataclass
class Plan:
    digest: str
    steps: list = field(default_factory=list)
    new_pipelines: list = field(default_factory=list)

    def lines(self):
        return [f"[apply] new pipeline {p['key']} with {len(p['stages'])} stages" for p in self.new_pipelines] + [
            s.line() for s in self.steps]


def _check(document):
    if not isinstance(document, dict) or set(document) - {"pipelines", "choices", "brands", "sources"}:
        raise ValueError("A configuration has `pipelines`, `choices`, `brands` and `sources` only.")
    for part, fields in (("brands", schema.BRAND_FIELDS), ("sources", schema.SOURCE_FIELDS)):
        items = document.get(part, [])
        keys = [i.get("key") for i in items] if isinstance(items, list) else [None]
        if None in keys or len(set(keys)) != len(keys) or any(set(i) - {"key", *fields} - {"position"} for i in items):
            raise ValueError(f"`{part}` is a list with each key once and the known fields only.")
        if part == "sources" and any("position" in i for i in items):
            raise ValueError("A source's place is its place in the list.")
    pipelines = document.get("pipelines", [])
    if not isinstance(pipelines, list) or len({p.get("key") for p in pipelines}) != len(pipelines):
        raise ValueError("`pipelines` is a list with each key once.")
    for p in pipelines:
        keys = [s.get("key") for s in p.get("stages", [])]
        if not p.get("key") or not p.get("name") or not keys or len(set(keys)) != len(keys):
            raise ValueError(f"Pipeline {p.get('key')!r} needs a key, a name and stages with each key once.")
    choices = document.get("choices", {})
    if not isinstance(choices, dict) or set(choices) - set(CHOICE_FIELDS):
        raise ValueError(f"`choices` has the fields {', '.join(CHOICE_FIELDS)} only.")
    for name, items in choices.items():
        keys = [c.get("key") for c in items]
        if len(set(keys)) != len(keys) or any(not c.get("label") for c in items):
            raise ValueError(f"Choices of {name} need a label and each key once.")


def _drift(project_id, row, actor_id):
    """Who changed this row last, if not the configuration account."""
    last = SchemaChange.objects.using(ALIAS).filter(project_id=project_id, model=row._meta.label,
                                                    row=str(row.pk)).order_by("-id").first()
    if last is None or last.actor_id == actor_id:
        return ""
    return f"changed in the database by {last.actor.email} on {last.created_at:%Y-%m-%d}"


def _stage_values(spec):
    return {f: spec.get(f, DEFAULTS[f]) for f in schema.STAGE_FIELDS if f != "name"} | {"name": spec["name"]}


def plan(*, tenant_id, project_id, document):
    """What `apply` would do, in order. Reads only."""
    _check(document)
    _primary()
    actor_id = config_actor(project_id)
    out = Plan(digest=sha256(dumps(document, sort_keys=True).encode()).hexdigest())
    project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant_id=tenant_id).first())
    for spec in document.get("pipelines", []):
        pipeline = Pipeline.objects.using(ALIAS).filter(project=project, key=spec["key"]).first()
        if pipeline is None:
            out.new_pipelines.append(spec)
            continue
        values = {"name": spec["name"], **({"follow_up_bands": spec["follow_up_bands"]} if "follow_up_bands" in spec else {})}
        diff = {k: v for k, v in values.items() if getattr(pipeline, k) != v}
        if diff:
            out.steps.append(Step("edit_pipeline", dict(pipeline_key=pipeline.key, values=diff),
                                  f"{pipeline.key}: " + ", ".join(f"{k} {getattr(pipeline, k)!r} → {v!r}" for k, v in diff.items()),
                                  drift=_drift(project_id, pipeline, actor_id)))
        rows = {s.key: s for s in Stage.objects.using(ALIAS).filter(pipeline=pipeline)}
        wanted = [s["key"] for s in spec["stages"]]
        for stage in spec["stages"]:
            values = _stage_values(stage)
            row = rows.get(stage["key"])
            if row is None:
                settings = {k: v for k, v in values.items() if k not in ("name", "archived") and v != DEFAULTS[k]}
                out.steps.append(Step("add_stage", dict(pipeline_key=pipeline.key, key=stage["key"], name=values["name"],
                                                        **settings), f"{pipeline.key}: add stage {stage['key']}"))
                continue
            diff = {k: v for k, v in values.items() if getattr(row, k) != v}
            if diff:
                said = ", ".join(f"{k} {getattr(row, k)!r} → {v!r}" for k, v in diff.items())
                step = Step("edit_stage", dict(pipeline_key=pipeline.key, stage_key=row.key, values=diff),
                            f"{pipeline.key}/{row.key}: {said}", drift=_drift(project_id, row, actor_id))
                if (diff.get("archived") is True or "outcome" in diff) and Deal.objects.using(ALIAS).filter(stage=row).exists():
                    step.blocked = "deals are on this stage; move them first"
                out.steps.append(step)
        for key, row in rows.items():
            if key in wanted or row.archived:
                continue
            step = Step("edit_stage", dict(pipeline_key=pipeline.key, stage_key=key, values={"archived": True}),
                        f"{pipeline.key}/{key}: not in the configuration, archive", drift=_drift(project_id, row, actor_id))
            deals = Deal.objects.using(ALIAS).filter(stage=row).count()
            if deals:
                step.blocked = f"{deals} deals are on this stage; move them first"
            out.steps.append(step)
        current = [s.key for s in sorted(rows.values(), key=lambda s: (s.position, s.key))]
        order = wanted + [k for k in current if k not in wanted]
        if order != current + [k for k in wanted if k not in rows]:
            out.steps.append(Step("reorder_stages", dict(pipeline_key=pipeline.key, keys=order),
                                  f"{pipeline.key}: order {', '.join(order)}"))
    for name, items in document.get("choices", {}).items():
        rows = {c.key: c for c in FieldChoice.objects.using(ALIAS).filter(project=project, field=name)}
        for position, item in enumerate(items):
            values = {"label": item["label"], "enabled": item.get("enabled", True), "position": position}
            row = rows.get(item["key"])
            if row is None:
                out.steps.append(Step("save_choice", dict(field=name, key=item["key"], **values),
                                      f"{name}: add choice {item['key']}"))
                continue
            diff = {k: v for k, v in values.items() if getattr(row, k) != v}
            if diff:
                said = ", ".join(f"{k} {getattr(row, k)!r} → {v!r}" for k, v in diff.items())
                out.steps.append(Step("save_choice", dict(field=name, key=row.key, **diff), f"{name}/{row.key}: {said}",
                                      drift=_drift(project_id, row, actor_id)))
        named = {i["key"] for i in items}
        # A choice the document leaves out is retired and goes after the named ones, in the order it had.
        left = sorted((row for key, row in rows.items() if key not in named), key=lambda row: (row.position, row.key))
        for position, row in enumerate(left, start=len(items)):
            diff = {k: v for k, v in (("enabled", False), ("position", position)) if getattr(row, k) != v}
            if diff:
                out.steps.append(Step("save_choice", dict(field=name, key=row.key, **diff),
                                      f"{name}/{row.key}: not in the configuration, retire" if "enabled" in diff
                                      else f"{name}/{row.key}: retired, position {position}",
                                      drift=_drift(project_id, row, actor_id)))
    _plan_brands_and_sources(out, project, document, actor_id)
    return out


def _current(row, field):
    return (row.brand.key if row.brand_id else "") if field == "brand" else getattr(row, field)


def _plan_brands_and_sources(out, project, document, actor_id):
    if "brands" in document:
        rows = {b.key: b for b in Brand.objects.using(ALIAS).filter(project=project)}
        for spec in document["brands"]:
            values = {k: v for k, v in spec.items() if k != "key"}
            row = rows.get(spec["key"])
            if row is None:
                out.steps.append(Step("save_brand", dict(key=spec["key"], **values), f"brand: add {spec['key']}"))
                continue
            diff = {k: v for k, v in values.items() if getattr(row, k) != v}
            if diff:
                out.steps.append(Step("save_brand", dict(key=row.key, **diff), f"brand/{row.key}: " + ", ".join(
                    f"{k} {getattr(row, k)!r} → {v!r}" for k, v in diff.items()), drift=_drift(project.pk, row, actor_id)))
        for key in rows.keys() - {b["key"] for b in document["brands"]}:
            out.steps.append(Step("save_brand", dict(key=key), f"brand/{key}: not in the configuration",
                                  blocked="a brand is never removed; keep it in the configuration"))
    if "sources" not in document:
        return
    rows = {s.key: s for s in LeadSource.objects.using(ALIAS).select_related("brand").filter(project=project)}
    for position, spec in enumerate(document["sources"]):
        values = {k: v for k, v in spec.items() if k != "key"} | {"position": position}
        row = rows.get(spec["key"])
        if row is None:
            out.steps.append(Step("save_source", dict(key=spec["key"], **values), f"source: add {spec['key']}"))
            continue
        diff = {k: v for k, v in values.items() if _current(row, k) != v}
        if diff:
            out.steps.append(Step("save_source", dict(key=row.key, **diff), f"source/{row.key}: " + ", ".join(
                f"{k} {_current(row, k)!r} → {v!r}" for k, v in diff.items()), drift=_drift(project.pk, row, actor_id)))
    named = {s["key"] for s in document["sources"]}
    left = sorted((r for k, r in rows.items() if k not in named), key=lambda r: (r.position, r.key))
    for position, row in enumerate(left, start=len(document["sources"])):
        diff = {k: v for k, v in (("enabled", False), ("autopilot", False), ("position", position)) if getattr(row, k) != v}
        if diff:
            out.steps.append(Step("save_source", dict(key=row.key, **diff),
                                  f"source/{row.key}: not in the configuration, switch off" if "enabled" in diff
                                  else f"source/{row.key}: off, position {position}", drift=_drift(project.pk, row, actor_id)))


def apply(*, tenant_id, project_id, document, overwrite=False):
    """Run the plan as the configuration account. Drift is skipped unless `overwrite`; blocked steps never run.
    Command ids derive from the document and the step, so running the same apply again changes nothing."""
    result = plan(tenant_id=tenant_id, project_id=project_id, document=document)
    actor_id = config_actor(project_id)
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    if result.new_pipelines:
        configure_pipelines(tenant_id=tenant_id, project_id=project_id, pipelines=result.new_pipelines)
    done, skipped = [], []
    for index, step in enumerate(result.steps):
        if step.blocked or (step.drift and not overwrite):
            skipped.append(step)
            continue
        command_id = uuid5(_STEPS, f"{result.digest}:{index}:{step.op}:{step.says}")
        getattr(schema, step.op)(**scope, **step.args, command_id=command_id)
        done.append(step)
    return result, done, skipped


def undo(*, tenant_id, project_id, change_id):
    """Undo one recorded change as the configuration account (the schema command checks nothing changed since)."""
    actor_id = config_actor(project_id)
    return schema.undo_schema_change(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                                     change_id=change_id, command_id=uuid5(_STEPS, f"undo:{change_id}"))


def dump(*, tenant_id, project_id):
    """The project's configuration as a document, the starting point an agent edits."""
    _primary()
    project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant_id=tenant_id).first())
    pipelines = []
    for pipeline in Pipeline.objects.using(ALIAS).filter(project=project).order_by("position", "key"):
        stages = []
        for stage in Stage.objects.using(ALIAS).filter(pipeline=pipeline).order_by("position", "key"):
            spec = {"key": stage.key, "name": stage.name}
            spec |= {f: getattr(stage, f) for f in DEFAULTS if getattr(stage, f) != DEFAULTS[f]}
            stages.append(spec)
        pipelines.append({"key": pipeline.key, "name": pipeline.name,
                          **({"follow_up_bands": pipeline.follow_up_bands} if pipeline.follow_up_bands else {}),
                          "stages": stages})
    choices = {}
    for choice in FieldChoice.objects.using(ALIAS).filter(project=project).order_by("field", "position", "key"):
        item = {"key": choice.key, "label": choice.label}
        if not choice.enabled:
            item["enabled"] = False
        choices.setdefault(choice.field, []).append(item)
    brands = []
    for brand in Brand.objects.using(ALIAS).filter(project=project).order_by("key"):
        brands.append({"key": brand.key, "name": brand.name, **({"sending_address": brand.sending_address}
                                                                if brand.sending_address else {})})
    sources = []
    for source in LeadSource.objects.using(ALIAS).select_related("brand").filter(project=project).order_by("position", "key"):
        item = {"key": source.key, "name": source.name}
        item |= {f: _current(source, f) for f in ("brand", "sender", "replies", "bcc", "reply_standard", "autopilot",
                                                    "enabled", "excluded_markets", "pipeline_key")
                 if _current(source, f) != SOURCE_DEFAULTS[f]}
        sources.append(item)
    return {"pipelines": pipelines, "choices": choices, "brands": brands, "sources": sources}
