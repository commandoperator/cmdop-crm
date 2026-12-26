"""One invented person, organization, project and a few inquiries. A second run changes nothing."""
from datetime import timedelta
from pathlib import Path

import django
from django.conf import settings

# Like provision.py: only a one-off process uses the owner's password.
settings.DATABASES["default"].update(USER="example_crm_owner", PASSWORD=Path("/run/secrets/owner_password").read_text().strip())
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

from cmdop_crm.access.models import Project  # noqa: E402
from cmdop_crm.access.sales import set_sales_access  # noqa: E402
from cmdop_crm.access.services import provision_organization  # noqa: E402
from cmdop_crm.crm.apps.sales.bulk_import import run  # noqa: E402
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor  # noqa: E402
from cmdop_crm.crm.apps.sales.services import configure_lead_sources  # noqa: E402

EMAIL = "owner@example.com"
PEOPLE = (
    ("Sofia Marin", "sofia@example.com", "Marin Motors", "How much is access for about 5,000 requests a day?", "email", 3),
    ("Tom Ellis", "tom@example.org", "Ellis Cars", "Can we try it for a week before we decide?", "phone", 20),
    ("Nora Hill", "nora@example.net", "Hill and Sons", "Do you also have photos of the interior?", "email", 49),
    ("Lena Park", "lena@example.com", "Park Studio", "We need an invoice for the year. Is that possible?", "telegram", 130),
)
user, _ = get_user_model().objects.get_or_create(email=EMAIL, defaults={"username": EMAIL})
tenant, _ = provision_organization(name="Example Team", owner_user_id=user.pk, projects=["Website"])
place = {"tenant_id": tenant, "project_id": Project.objects.get(tenant_id=tenant).pk}
set_sales_access(**place, user_id=user.pk, read=True, change=True)
configure_lead_sources(**place, brands=[], sources=[{"key": "website", "name": "Website", "sender": "arrived"}])
provision_intake_actor(**place)
contacts, leads = [], []
for number, (name, email, company, message, channel, hours) in enumerate(PEOPLE, 1):
    if number > 1:
        contacts.append({"type": "contact", "source": "demo", "id": str(number), "name": name, "emails": [email], "phones": []})
    leads.append({"type": "lead", "key": f"demo-lead:{number}", "source": "website", "status": "contacted" if number == 4 else "new", "name": name,
                 "received_at": (timezone.now() - timedelta(hours=hours)).isoformat(), "email": email, "phone": "", "company": company,
                 "message": message, "contact_channel": channel, "contact_handle": "@sample_name" if channel == "telegram" else "",
                 "details": {"country": "DE"}})
marker = Path("/state/organization")
if not marker.exists():
    result = run(**place, rows=contacts + leads, apply=True)
    if not result.applied:
        raise SystemExit(f"The invented records were refused: {result}")
    marker.write_text(str(tenant))
print(f"ready: open https://crm.localhost and sign in as {EMAIL}; the code is in `docker compose logs django`")
