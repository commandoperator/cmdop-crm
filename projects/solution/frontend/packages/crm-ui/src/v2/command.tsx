import { useState } from 'react';
import {
  Command, CommandEmpty, CommandGroup, CommandInput, CommandItem as CommandRow, CommandList, CommandShortcut,
  Dialog, DialogContent, DialogDescription, DialogTitle,
} from '@djangocfg/ui-core/components';

// CRM V2 command menu (⌘K): one field that finds a place or a command, in the Spotlight rhythm.
// Built from ui-core's Command inside its Dialog; the host lists only what it can run.

export type CommandItem = Readonly<{
  id: string;
  label: string;
  /** Group heading, e.g. "Go to" or "This conversation". */
  group: string;
  /** Shown on the right, e.g. "⌘1". */
  hint?: string;
  /** Extra words the search matches, e.g. a person's address. */
  keywords?: string;
}>;

export type CommandMenuProps = {
  items: readonly CommandItem[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRun: (id: string) => void;
  /** Initial search text (stories). */
  query?: string;
};

/** Every typed word must appear in the label, group or keywords: predictable, unlike fuzzy scoring. */
function match(_value: string, search: string, keywords?: string[]): number {
  const text = (keywords ?? []).join(' ').toLowerCase();
  return search.toLowerCase().split(/\s+/).filter(Boolean).every((word) => text.includes(word)) ? 1 : 0;
}

// Keep the search inside the dialog so it is discarded when the dialog closes.
function CommandSearch({ initial }: { initial: string }) {
  const [query, setQuery] = useState(initial);
  return <CommandInput value={query} onValueChange={setQuery} placeholder="Find a place or a command"/>;
}

export function CommandMenu({ items, open, onOpenChange, onRun, query: first = '' }: CommandMenuProps) {
  const groups = [...new Set(items.map((item) => item.group))];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="v2-command gap-0 overflow-hidden p-0 sm:max-w-lg">
        <DialogTitle className="sr-only">Commands</DialogTitle>
        <DialogDescription className="sr-only">Find a place or a command</DialogDescription>
        <Command label="Find a place or a command" filter={match} className="[&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-muted-foreground">
          <CommandSearch initial={first} />
          <CommandList>
            <CommandEmpty>Nothing matches.</CommandEmpty>
            {groups.map((group) => (
              <CommandGroup key={group} heading={group}>
                {items.filter((item) => item.group === group).map((item) => (
                  <CommandRow key={item.id} value={item.id} keywords={[item.label, item.group, item.keywords ?? '']} onSelect={() => onRun(item.id)}>
                    {item.label}
                    {item.hint ? <CommandShortcut>{item.hint}</CommandShortcut> : null}
                  </CommandRow>
                ))}
              </CommandGroup>
            ))}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  );
}
