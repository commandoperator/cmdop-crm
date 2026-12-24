# {{name}} CRM instance . The core is core/ at a release tag; never edit files under it.
export CORE_REF CORE_SRC
CRM_CORE := python3 -I -B core/projects/instance/crm_core.py --root .
# The plans include the lead intake where the operator names its private bridge.
INTAKE := $(if $(CRM_INTAKE_NETWORK),--intake)

.PHONY: crm-core-provision-plan crm-core-public-plan help crm-core-status crm-core-update crm-core-try crm-core-back crm-core-workspace crm-core-check crm-core-compose django-check
help:  ## list targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /	/'

crm-core-compose:  ## print the private Web Compose plan without creating resources
	@$(CRM_CORE) compose $(INTAKE)

crm-core-provision-plan:  ## the same plan with the one-off step that creates or updates the schema and Web role
	@$(CRM_CORE) compose --provision

crm-core-public-plan:  ## the same plan behind the public reverse proxy; prints it, publishes nothing
	@$(CRM_CORE) compose --public $(INTAKE)

crm-core-status:  ## pinned core release against the newest core-v* tag
	@$(CRM_CORE) status

crm-core-update:  ## update CORE_REF=core-vX.Y.Z, check Django and refresh the lock
	@test -n "$$CORE_REF" || { echo "CORE_REF=core-vX.Y.Z is required"; exit 2; }
	@$(CRM_CORE) update "$$CORE_REF"

crm-core-try:  ## try the last commit of a local Core checkout, CORE_SRC=path, before it is released
	@test -n "$$CORE_SRC" || { echo "CORE_SRC=path to a CRM Core checkout is required"; exit 2; }
	@$(CRM_CORE) try "$$CORE_SRC"

crm-core-back:  ## leave the trial and return to the pinned release
	@$(CRM_CORE) back

crm-core-workspace:  ## regenerate frontend/pnpm-workspace.yaml and package.json from the core
	@$(CRM_CORE) workspace

crm-core-check:  ## core clean at a tag, no instance file in core, no core import of instance code, no drift
	@$(CRM_CORE) check

django-check:  ## Django system check and migration drift with the instance's test composition
	@$(CRM_CORE) django-check
