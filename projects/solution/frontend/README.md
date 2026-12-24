# Frontend

| Folder | Holds |
|---|---|
| `apps/web` | the Next.js application ([README](apps/web/README.md)) |
| `packages/crm-ui` | the screens. They never fetch: the page passes data and handlers, and an action without a handler is not drawn |
| `packages/conversations` | one conversation, whatever the channel |
| `packages/call-room` | the room of a video call |
| `packages/deployment-profiles` | names, address and menu of one deployment. Replace this package to make the CRM yours |
| `profiles` | example menus and words for two kinds of business |

`apps/storybook` and `packages/realty` hold only a `package.json`. The lockfile needs them; their sources are not published yet.

```sh
pnpm install --frozen-lockfile
pnpm --filter @reforms-crm/web check
pnpm --filter @reforms-crm/web build
```
