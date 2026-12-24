/**
 * A channel is a profile, not a component: the thread and the reply dock read it for what differs between e-mail and a
 * messenger. Review before Send is not here on purpose: every channel has it, and no profile can turn it off.
 */
export type Channel = Readonly<{
  id: string;
  /** Shown to the person ("E-mail", "Telegram"). */
  name: string;
  /** The message has a subject line (e-mail). */
  subject: boolean;
  /**
   * The key that opens Review. `mod-enter`: Enter is a new line, ⌘/Ctrl+Enter opens Review (e-mail). `enter`: Enter opens Review, Shift+Enter is a new line (messengers).
   */
  reviewKey: 'mod-enter' | 'enter';
  /** The formatting toolbar. Off until the server renders the document per channel. */
  formatting: boolean;
  /** `mail`: sender address and recipients under the name. `chat`: the name only. */
  layout: 'mail' | 'chat';
  placeholder: string;
}>;

export const emailChannel: Channel = {
  id: 'email', name: 'E-mail', subject: true, reviewKey: 'mod-enter', formatting: false, layout: 'mail', placeholder: 'Write a reply',
};

export const messengerChannel: Channel = {
  id: 'messenger', name: 'Messenger', subject: false, reviewKey: 'enter', formatting: false, layout: 'chat', placeholder: 'Message',
};

/** How the key that opens Review is written for this channel, for titles and hints. */
export function reviewKeyHint(channel: Channel): string {
  return channel.reviewKey === 'enter' ? '↵' : '⌘↵';
}
