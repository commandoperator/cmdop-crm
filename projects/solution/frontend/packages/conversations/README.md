# @reforms-crm/conversations

How the CRM reads and answers any conversation: e-mail now, messengers later. One model for every channel, a channel
profile for the differences, a TipTap composer, review before every send. Presentation only: the host passes data and
handlers; nothing here fetches.

## What is here

| Part | File | What |
|---|---|---|
| Model | `src/model.ts` | `ThreadMessage`, `Delivery`, `ReplyDraft`, `ReplyDockState` |
| Channels | `src/channels.ts` | `emailChannel`, `messengerChannel`: subject, the key that opens Review, formatting, wording |
| Plain text | `src/plain.ts` | `docToPlain`: the TipTap document as the plain text that is sent (phase A), line for line |
| Thread | `src/thread.tsx` | the transcript: bubbles, day dividers, folded quotes, attachments, delivery, jump to latest |
| Bottom pin | `src/pin.ts`, `src/use-pinned-scroll.ts` | stays at the newest message while the reader is there, also when the keyboard opens |
| Composer | `src/composer.tsx` | TipTap (`@djangocfg/widget-editor/markdown`) with the channel's keys |
| Reply dock | `src/reply-dock.tsx` | rest line → writing → review in place → send; never a dialog |

## Rules

- Writing never sends. Every channel goes through Review (exact envelope and body, then Send, guarded 400 ms).
- Phase A sends plain text exactly as Review shows it. Formatting per channel comes with the
  server renderer ; until then e-mail has no toolbar.
- The composer keeps the widget-chat invariants it inherits: IME composition never submits; no `...props` spread onto
  the editable element.

## Source and licence

Parts of this package are adapted from django-cfg `@djangocfg/widget-chat` **0.1.85**, MIT, © 2025 Reforms.ai; the licence is in `LICENSE.widget-chat` and each adapted file says so in its
header. Adapted: the pin decision (`core/screen/pin.ts` → `src/pin.ts`) and hold-the-bottom
(`primitives/transcript/use-hold-bottom.ts` → `src/use-pinned-scroll.ts`). Not taken: the `use-stick-to-bottom`
engine (an instant pin instead: e-mail does not stream), `store.send`, AI streaming status, KaTeX/Mermaid/Prism, the
assistant shell. This is a fork the CRM owns; it does not track widget-chat.
