"""SaaS sales configuration: one pipeline for new business.

A software product sells by a short B2B path: first contact, qualification, a demo or trial, a proposal, negotiation, then won or lost.
The open stages before the demo are the same keys Realty uses, so a cross-consumer report can line them up. Weights
feed the forecast and are a starting point to tune with the staff. An expansion pipeline waits for a real need.
"""

PIPELINES = [
    {"key": "new_business", "name": "New business", "stages": [
        {"key": "new", "name": "New", "weight": 5, "after_sent": "contacted"},
        {"key": "contacted", "name": "Contacted", "weight": 10},
        {"key": "qualified", "name": "Qualified", "weight": 25},
        {"key": "demo", "name": "Demo or trial", "weight": 40},
        {"key": "proposal", "name": "Proposal", "weight": 60},
        {"key": "negotiation", "name": "Negotiation", "weight": 80},
        {"key": "won", "name": "Won", "outcome": "won", "weight": 100},
        {"key": "lost", "name": "Lost", "outcome": "lost", "weight": 0}]},
]


def seed_saas_sales(*, tenant_id, project_id):
    from cmdop_crm.crm.apps.sales.services import configure_pipelines
    return configure_pipelines(tenant_id=tenant_id, project_id=project_id, pipelines=PIPELINES)
