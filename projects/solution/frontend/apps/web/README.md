# Web

The browser talks only to this application. It forwards a closed list of requests to Django and rebuilds every answer from the fields a page
needs, so a new field in Django does not reach a browser by itself. A changed list has a new SHA-256 digest and does not start until somebody
has reviewed it (`app/_lib/gateway`).

| Setting | Meaning |
|---|---|
| `CRM_WEB_STAGE` | `production` for a real deployment |
| `CRM_WEB_PROFILE` | the profile from `packages/deployment-profiles` |
| `CRM_WEB_TENANT_ID` | the organization this address serves |
| `CRM_WEB_PUBLIC_ORIGIN` | the address; it must equal the one in the deployment package |
| `CRM_WEB_PROXY_VISITOR_SECRET` | signs the visitor's address for Django's limits |
| `CRM_WEB_SALES_HOST`, `CRM_WEB_LEAD_MARKS`, `CRM_WEB_LEAD_CONVERT`, `CRM_WEB_DEAL_MOVES`, `CRM_WEB_ASSISTANT` | `enabled` turns a part on |
| `CRM_WEB_REPLIES` | `enabled` shows Reply. A confirmed reply is real mail to a real person, and Django needs its own permission to send as well |

`check` runs the types and the tests. The tests need no server.
