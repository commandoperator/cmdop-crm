import type { CommandItem } from '@reforms-crm/ui';

type SenderAction = { action: 'open'; name: string } | { action: 'add'; name: string; email: string };

// Web and the sample mailboxes share the same destinations. Only the host
// knows whether the selected conversation has an actionable sender.
export function mailCommands({ sales, sender }: { sales: boolean; sender?: SenderAction }): CommandItem[] {
  const items: CommandItem[] = [
    { id: 'go-reply', label: 'Needs reply', group: 'Go to' },
    { id: 'go-waiting', label: 'Waiting on them', group: 'Go to' },
    { id: 'go-all', label: 'All mail', group: 'Go to' },
    { id: 'go-people', label: 'People', group: 'Go to' },
    ...(sales ? [{ id: 'go-sales', label: 'Sales', group: 'Go to' }] : []),
    { id: 'go-settings', label: 'Settings', group: 'Go to' },
  ];
  if (sender?.action === 'open') {
    items.push({ id: 'open-person', label: `Open ${sender.name} in People`, group: 'This conversation' });
  } else if (sender?.action === 'add') {
    items.push({ id: 'add-person', label: `Add ${sender.name} to People`, group: 'This conversation', keywords: sender.email });
  }
  return items;
}
