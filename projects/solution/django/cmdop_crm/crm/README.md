# CRM applications

| App | Holds |
|---|---|
| [contacts](apps/contacts/) | people, companies, their addresses and how they belong together |
| [inquiry_contacts](apps/inquiry_contacts/) | mail: which conversation belongs to whom, the inbox, drafts and files |
| [sales](apps/sales/) | leads, deals, stages, field history, import and the signed intake for new leads |
| [assistant](apps/assistant/) | runs, their log and the tools an assistant may call. It reads and proposes |

`cmdop_crm.crm.CRMConfig` owns the URLs and the admin. Every write is a command with an id, so a repeated request changes nothing twice, and every
command checks the person's grants under a lock.
