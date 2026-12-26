"""The Web routes under the mount of a host project (`cmdop_crm.extension`)."""
from cmdop_crm import routes
from cmdop_crm.extension import CrmExtension

_crm = CrmExtension.current()
urlpatterns = routes.embedded(routes.web(lead_marks=_crm.lead_marks, lead_convert=_crm.lead_convert, deal_moves=_crm.deal_moves))
