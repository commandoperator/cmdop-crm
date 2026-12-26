"""The owner's schema commands (stages and choices; pipelines' follow-up bands, brands and
lead sources).

Stages: rename, add, reorder, weight, owner-only, contact type, follow-up rule, outcome, archive. Choices: the
values of budget band, area and product. Schema changes are the owner's (`sales_final`).
Every command is one `SchemaChange` with its values before and after, and can be undone once. Nothing is deleted:
"remove" archives a stage with no deal on it, or retires a choice, which stays on the deals that hold it.
"""
import re
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

from cmdop_crm.access.sales import lock_sales_actor
from cmdop_crm.access.services import ALIAS, _require

from . import followups
from .models import CHOICE_FIELDS, Brand, Deal, FieldChoice, LeadSource, Pipeline, SchemaChange, Stage

STAGE_FIELDS = ("name", "weight", "owner_only", "contact_type", "follow_up_days", "follow_up_every", "follow_up_dates",
                "outcome",
                "archived", "after_sent", "after_reply")
PIPELINE_FIELDS = ("name", "follow_up_bands")
BRAND_FIELDS = ("name", "sending_address")
SOURCE_FIELDS = ("name", "position", "brand", "sender", "bcc", "replies", "reply_standard", "autopilot", "enabled",
                 "excluded_markets", "pipeline_key")


SLUG = re.compile(r"[-a-zA-Z0-9_]+")


class SchemaConflict(RuntimeError):
    """The schema changed since, or the change would strand deals."""


def _digest(payload):
    return sha256(dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _clean_stage(values):
    out = {}
    for field, value in values.items():
        if field == "name":
            if type(value) is not str or not value.strip() or len(value) > 120:
                raise ValueError("A stage needs a name of at most 120 characters.")
            value = value.strip()
        elif field == "weight" and (type(value) is not int or not 0 <= value <= 100):
            raise ValueError("A weight is 0 to 100.")
        elif field in ("owner_only", "archived") and type(value) is not bool:
            raise ValueError("Expected yes or no.")
        elif field == "contact_type" and value not in ("", *Stage.ContactType.values):
            raise ValueError("Unknown contact type.")
        elif field == "outcome" and value not in Stage.Outcome.values:
            raise ValueError("Unknown outcome.")
        elif field in ("after_sent", "after_reply") and (type(value) is not str or len(value) > 64 or value and not
                                                         SLUG.fullmatch(value)):
            raise ValueError("A mail move names a stage key, or nothing.")
        elif field == "follow_up_dates":
            followups.validate_dates(value)
        elif field not in STAGE_FIELDS:
            raise ValueError("This stage setting is not edited here.")
        out[field] = value
    if "follow_up_days" in out or "follow_up_every" in out:
        followups.validate_rule(out.get("follow_up_days", []), out.get("follow_up_every"))
    return out


def _apply_stage(stage, values):
    """Set stage values after the checks that keep deals where they are; returns {field: [before, after]}."""
    has_deals = Deal.objects.using(ALIAS).filter(stage=stage).exists()
    if has_deals and ((values.get("archived") is True and not stage.archived)
                      or ("outcome" in values and values["outcome"] != stage.outcome)):
        raise SchemaConflict("Deals are on this stage; move them first.")
    after = {f: values.get(f, getattr(stage, f)) for f in STAGE_FIELDS}
    live_open = Stage.objects.using(ALIAS).filter(pipeline_id=stage.pipeline_id, archived=False,
                                                  outcome=Stage.Outcome.OPEN).exclude(pk=stage.pk).exists()
    if not live_open and (after["archived"] or after["outcome"] != Stage.Outcome.OPEN):
        raise SchemaConflict("A pipeline keeps at least one open stage.")
    changes = {f: [getattr(stage, f), v] for f, v in values.items() if getattr(stage, f) != v}
    if changes:
        for field, (_, value) in changes.items():
            setattr(stage, field, value)
        stage.save(using=ALIAS, update_fields=tuple(changes))
    return changes


def _begin(scope, command_id, payload):
    if not isinstance(command_id, UUID):
        raise ValueError("A command UUID is required.")
    lock_sales_actor(**scope, action="sales_final")
    digest = _digest(payload)
    receipt = SchemaChange.objects.using(ALIAS).filter(project_id=scope["project_id"], actor_id=scope["actor_id"],
                                                       command_id=command_id).first()
    if receipt is not None and receipt.payload_digest != digest:
        raise SchemaConflict("Command already used with different input.")
    return digest, receipt


def _record(scope, command_id, digest, row, changes, created=False, reverses=None):
    if not changes:
        raise ValueError("Nothing to change.")
    return SchemaChange.objects.using(ALIAS).create(
        project_id=scope["project_id"], actor_id=scope["actor_id"], command_id=command_id, payload_digest=digest,
        model=row._meta.label, row=str(row.pk), created=created, changes=changes, reverses=reverses)


def _pipeline(scope, key):
    return _require(Pipeline.objects.using(ALIAS).select_for_update().filter(
        project_id=scope["project_id"], project__tenant_id=scope["tenant_id"], key=key).first())


def edit_stage(*, actor_id, tenant_id, project_id, pipeline_key, stage_key, values, command_id):
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    if not isinstance(values, dict) or not values:
        raise ValueError("Nothing to change.")
    clean = _clean_stage(values)
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(edit=[pipeline_key, stage_key], values=clean))
        if receipt is not None:
            return receipt.pk
        pipeline = _pipeline(scope, pipeline_key)
        stage = _require(Stage.objects.using(ALIAS).select_for_update().filter(pipeline=pipeline,
                                                                               key=stage_key).first())
        if "follow_up_days" in clean or "follow_up_every" in clean:
            followups.validate_rule(clean.get("follow_up_days", stage.follow_up_days),
                                    clean.get("follow_up_every", stage.follow_up_every))
        return _record(scope, command_id, digest, stage, _apply_stage(stage, clean)).pk


def add_stage(*, actor_id, tenant_id, project_id, pipeline_key, key, name, command_id, **settings):
    """Add a stage at the end of a pipeline; `reorder_stages` puts it in place. Its key is fixed for good."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    if type(key) is not str or not key or len(key) > 64 or not key.replace("_", "").isalnum() or not key.islower():
        raise ValueError("A stage key is lower-case letters, digits and underscores.")
    clean = _clean_stage({"name": name, **settings})
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(add=[pipeline_key, key], values=clean))
        if receipt is not None:
            return receipt.pk
        pipeline = _pipeline(scope, pipeline_key)
        if Stage.objects.using(ALIAS).filter(pipeline=pipeline, key=key).exists():
            raise SchemaConflict("This pipeline already has that key.")
        last = Stage.objects.using(ALIAS).filter(pipeline=pipeline).order_by("-position").first()
        clean.pop("archived", None)
        stage = Stage.objects.using(ALIAS).create(pipeline=pipeline, key=key,
                                                  position=(last.position + 1) if last else 0, **clean)
        # Recorded as "was archived, is live", so undoing the addition archives it again.
        return _record(scope, command_id, digest, stage, {"archived": [True, False]}, created=True).pk


def _order(pipeline):
    return list(Stage.objects.using(ALIAS).filter(pipeline=pipeline).order_by("position", "key")
                .values_list("key", flat=True))


def _set_order(pipeline, keys):
    for position, key in enumerate(keys):
        Stage.objects.using(ALIAS).filter(pipeline=pipeline, key=key).update(position=position)


def reorder_stages(*, actor_id, tenant_id, project_id, pipeline_key, keys, command_id):
    """Put a pipeline's stages in this order: every key of the pipeline, archived ones included, once."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    if not isinstance(keys, list) or any(type(k) is not str for k in keys):
        raise ValueError("An order is a list of stage keys.")
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(order=pipeline_key, keys=keys))
        if receipt is not None:
            return receipt.pk
        pipeline = _pipeline(scope, pipeline_key)
        before = _order(pipeline)
        if sorted(keys) != sorted(before) or len(set(keys)) != len(keys):
            raise ValueError("Name every stage of the pipeline once.")
        _set_order(pipeline, keys)
        return _record(scope, command_id, digest, pipeline, {"order": [before, keys]} if before != keys else {}).pk


def save_choice(*, actor_id, tenant_id, project_id, field, key, command_id, label=None, enabled=None,
                position=None):
    """Add a choice, or relabel, move, retire or restore one. Its key is fixed for good."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    if field not in CHOICE_FIELDS or type(key) is not str or not key.strip() or len(key) > 64:
        raise ValueError("Unknown field or invalid key.")
    if label is not None and (type(label) is not str or not label.strip() or len(label) > 120):
        raise ValueError("A label is 1 to 120 characters.")
    if (enabled is not None and type(enabled) is not bool) or (
            position is not None and (type(position) is not int or not 0 <= position <= 999)):
        raise ValueError("Invalid choice setting.")
    values = {f: v for f, v in (("label", label.strip() if label else None), ("enabled", enabled),
                                ("position", position)) if v is not None}
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(choice=[field, key], values=values))
        if receipt is not None:
            return receipt.pk
        choice = FieldChoice.objects.using(ALIAS).select_for_update().filter(
            project_id=project_id, field=field, key=key).first()
        if choice is None:
            if "label" not in values:
                raise ValueError("A new choice needs a label.")
            count = FieldChoice.objects.using(ALIAS).filter(project_id=project_id, field=field).count()
            choice = FieldChoice.objects.using(ALIAS).create(
                project_id=project_id, field=field, key=key, label=values["label"],
                position=values.get("position", count), enabled=values.get("enabled", True))
            return _record(scope, command_id, digest, choice, {"enabled": [False, choice.enabled]}, created=True).pk
        changes = {f: [getattr(choice, f), v] for f, v in values.items() if getattr(choice, f) != v}
        for field_name, (_, value) in changes.items():
            setattr(choice, field_name, value)
        if changes:
            choice.save(using=ALIAS, update_fields=tuple(changes))
        return _record(scope, command_id, digest, choice, changes).pk


def _email(value):
    if value:
        try:
            validate_email(value)
        except ValidationError as error:
            raise ValueError("Invalid email address.") from error
    return value


def _clean(values, fields, check):
    if not isinstance(values, dict) or set(values) - set(fields):
        raise ValueError("This setting is not edited here.")
    return {f: check(f, v) for f, v in values.items()}


def _assign(row, values):
    """Put `values` on a row (a source's brand by key, as the configuration names it); returns {field: [before,
    after]} for what really changed, and checks the source rules the database also enforces."""
    changes = {}
    for field, value in values.items():
        before = (row.brand.key if row.brand_id else "") if field == "brand" else getattr(row, field)
        if before != value:
            changes[field] = [before, value]
            if field == "brand":
                row.brand = Brand.objects.using(ALIAS).filter(project_id=row.project_id, key=value).first() if value else None
                if value and row.brand is None:
                    raise ValueError("A lead source names a brand this project does not have.")
            else:
                setattr(row, field, value)
    if isinstance(row, LeadSource):
        if row.autopilot and (row.replies != LeadSource.Replies.DRAFT or not row.enabled):
            raise SchemaConflict("Autopilot needs a source that drafts replies and is on.")
        if row.sender == LeadSource.Sender.BRAND and row.brand_id is None and row.replies == LeadSource.Replies.DRAFT:
            raise SchemaConflict("A source that replies from the brand's mailbox needs a brand.")
    return changes


def _set(row, values):
    changes = _assign(row, values)
    if changes:
        row.save(using=ALIAS, update_fields=list(changes))
    return changes


def _pipeline_value(field, value):
    if field == "name" and (type(value) is not str or not value.strip() or len(value) > 120):
        raise ValueError("A pipeline needs a name of at most 120 characters.")
    if field == "follow_up_bands":
        followups.validate_bands(value)
    return value.strip() if field == "name" else value


def edit_pipeline(*, actor_id, tenant_id, project_id, pipeline_key, values, command_id):
    """Rename a pipeline or set its follow-up bands."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    clean = _clean(values, PIPELINE_FIELDS, _pipeline_value)
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(pipeline=pipeline_key, values=clean))
        if receipt is not None:
            return receipt.pk
        pipeline = _pipeline(scope, pipeline_key)
        return _record(scope, command_id, digest, pipeline, _set(pipeline, clean)).pk


def _brand_value(field, value):
    if field == "name" and (type(value) is not str or not value.strip() or len(value) > 120):
        raise ValueError("A brand needs a name of at most 120 characters.")
    if field == "sending_address" and type(value) is not str:
        raise ValueError("Invalid email address.")
    return value.strip() if field == "name" else _email(value)


def _key(key):
    if type(key) is not str or not key or len(key) > 64 or not key.replace("_", "").isalnum() or not key.islower():
        raise ValueError("A key is lower-case letters, digits and underscores.")
    return key


def save_brand(*, actor_id, tenant_id, project_id, key, command_id, **values):
    """Add a brand or change its name or sending address. A brand is never removed."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    clean = _clean(values, BRAND_FIELDS, _brand_value)
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(brand=_key(key), values=clean))
        if receipt is not None:
            return receipt.pk
        brand = Brand.objects.using(ALIAS).select_for_update().filter(project_id=project_id, key=key).first()
        if brand is None:
            if "name" not in clean:
                raise ValueError("A new brand needs a name.")
            brand = Brand.objects.using(ALIAS).create(project_id=project_id, key=key, **clean)
            return _record(scope, command_id, digest, brand, {"name": [None, brand.name]}, created=True).pk
        return _record(scope, command_id, digest, brand, _set(brand, clean)).pk


def _source_value(field, value):
    if field == "name" and (type(value) is not str or not value.strip() or len(value) > 160):
        raise ValueError("A source needs a name of at most 160 characters.")
    if field == "position" and (type(value) is not int or not 0 <= value <= 999):
        raise ValueError("Invalid position.")
    if field in ("autopilot", "enabled") and type(value) is not bool:
        raise ValueError("Expected yes or no.")
    if field == "sender" and value not in LeadSource.Sender.values:
        raise ValueError("Unknown sender.")
    if field == "replies" and value not in LeadSource.Replies.values:
        raise ValueError("Unknown replies setting.")
    if field in ("brand", "pipeline_key", "reply_standard", "bcc") and type(value) is not str:
        raise ValueError("Expected text.")
    if field in ("brand", "pipeline_key") and value:
        _key(value)
    if field == "bcc":
        _email(value)
    if field == "reply_standard" and len(value) > 20000:
        raise ValueError("A reply standard is at most 20,000 characters.")
    if field == "excluded_markets" and (not isinstance(value, list) or any(type(m) is not str or not m.strip()
                                                                         for m in value)):
        raise ValueError("Excluded markets are a list of names.")
    return value.strip() if field == "name" else value


def save_source(*, actor_id, tenant_id, project_id, key, command_id, **values):
    """Add a lead source or change any of its settings. A source is never removed; it is switched off."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    clean = _clean(values, SOURCE_FIELDS, _source_value)
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(source=_key(key), values=clean))
        if receipt is not None:
            return receipt.pk
        if clean.get("pipeline_key") and not Pipeline.objects.using(ALIAS).filter(
                project_id=project_id, key=clean["pipeline_key"]).exists():
            raise ValueError("A lead source names a pipeline this project does not have.")
        source = LeadSource.objects.using(ALIAS).select_for_update().filter(project_id=project_id, key=key).first()
        if source is None:
            if "name" not in clean:
                raise ValueError("A new source needs a name.")
            count = LeadSource.objects.using(ALIAS).filter(project_id=project_id).count()
            source = LeadSource(project_id=project_id, key=key, name=clean["name"], position=count, enabled=False)
            _assign(source, {**clean, "enabled": clean.get("enabled", True)})
            source.save(using=ALIAS)
            # Recorded as "was off, is on", so undoing the addition switches it off (and autopilot with it).
            return _record(scope, command_id, digest, source, {
                "enabled": [False, source.enabled], **({"autopilot": [False, True]} if source.autopilot else {})},
                created=True).pk
        return _record(scope, command_id, digest, source, _set(source, clean)).pk


def undo_schema_change(*, actor_id, tenant_id, project_id, change_id, command_id):
    """Restore what one schema change replaced, once, if nothing changed it since. Undoing an added stage archives
    it (it must have no deals); undoing an added choice retires it."""
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    if not isinstance(change_id, int) or isinstance(change_id, bool):
        raise ValueError("Invalid change.")
    with transaction.atomic(using=ALIAS):
        digest, receipt = _begin(scope, command_id, dict(undo=change_id))
        if receipt is not None:
            return receipt.pk
        change = _require(SchemaChange.objects.using(ALIAS).select_for_update().filter(
            pk=change_id, project_id=project_id).first())
        if SchemaChange.objects.using(ALIAS).filter(reverses=change).exists():
            raise SchemaConflict("This change was already undone.")
        if change.model == Brand._meta.label and change.created:
            raise SchemaConflict("A brand is never removed; rename it instead.")
        if change.model in (Brand._meta.label, LeadSource._meta.label) or (
                change.model == Pipeline._meta.label and "order" not in change.changes):
            model = {Brand._meta.label: Brand, LeadSource._meta.label: LeadSource}.get(change.model, Pipeline)
            row = _require(model.objects.using(ALIAS).select_for_update().filter(
                pk=change.row, project_id=project_id).first())
            current = {f: (row.brand.key if row.brand_id else "") if f == "brand" else getattr(row, f)
                       for f in change.changes}
            if any(current[f] != after for f, (_, after) in change.changes.items()):
                raise SchemaConflict("Changed since; undo the later change first.")
            restore = {f: before for f, (before, _) in change.changes.items()}
            if model is LeadSource and restore.get("enabled") is False:
                restore = {"autopilot": False, **restore}  # switching a source off takes its autopilot with it
            return _record(scope, command_id, digest, row, _set(row, restore), reverses=change).pk
        if change.model == Pipeline._meta.label:
            pipeline = _require(Pipeline.objects.using(ALIAS).select_for_update().filter(
                pk=change.row, project_id=project_id).first())
            before, after = change.changes["order"]
            if _order(pipeline) != after:
                raise SchemaConflict("The order changed since; undo the later change first.")
            _set_order(pipeline, before)
            return _record(scope, command_id, digest, pipeline, {"order": [after, before]}, reverses=change).pk
        model = Stage if change.model == Stage._meta.label else FieldChoice
        row = _require(model.objects.using(ALIAS).select_for_update().filter(pk=change.row).first())
        if any(getattr(row, f) != after for f, (_, after) in change.changes.items()):
            raise SchemaConflict("Changed since; undo the later change first.")
        restore = {f: before for f, (before, _) in change.changes.items()}
        if model is Stage:
            changes = _apply_stage(row, restore)
        else:
            changes = {f: [getattr(row, f), v] for f, v in restore.items()}
            for field, value in restore.items():
                setattr(row, field, value)
            row.save(using=ALIAS, update_fields=tuple(restore))
        return _record(scope, command_id, digest, row, changes, reverses=change).pk


def check_choice(project_id, field, value, current):
    """A value for a field with choices must be an enabled choice, or what the deal already holds."""
    choices = FieldChoice.objects.using(ALIAS).filter(project_id=project_id, field=field)
    if not choices.exists():
        return
    values = value if isinstance(value, list) else ([value] if value else [])
    held = set(current if isinstance(current, list) else [current])
    allowed = set(choices.filter(enabled=True).values_list("key", flat=True))
    if any(v not in allowed and v not in held for v in values):
        raise ValueError("Pick one of the field's choices.")
