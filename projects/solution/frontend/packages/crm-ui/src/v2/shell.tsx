import { createContext, useCallback, useContext, useLayoutEffect, useState, type ReactNode } from 'react';
import { Avatar, AvatarFallback, Button } from '@djangocfg/ui-core/components';
import { ChevronLeft } from 'lucide-react';
import type { DeskCount } from '../desk';
import { SplitView } from './columns';
import './styles/index.css';

// CRM V2 window: one SplitView with the host's sidebar around Desk, People, Sales and Settings.
// Columns are CRM's own (columns.tsx, from ui-core 2.1.739); the sidebar and controls are ui-core's macOS kit.

export type MailQueue = 'reply' | 'waiting' | 'all';
/**
 * The engine's work lists beside Mail's queues: drafts ready to send, follow-ups due today, new
 * leads and leads held for review. A host shows one only when it reads it; its count may be absent (then unknown).
 */
export type MailList = 'ready' | 'follow_ups' | 'new_leads' | 'held';
export type V2Section = 'people' | 'sales' | 'settings';
/** Phone stack: the sidebar, the list, or the open item. At desktop widths every column shows. */
export type V2PhoneView = 'queues' | 'list' | 'detail';

export const queueLabel: Record<MailQueue | MailList, string> = {
  reply: 'Needs reply', waiting: 'Waiting on them', all: 'All mail',
  ready: 'Ready to send', follow_ups: 'Follow-ups due today', new_leads: 'New leads', held: 'Held for review',
};
export const sectionLabel: Record<V2Section, string> = { people: 'People', sales: 'Sales', settings: 'Settings' };

/**
 * Words a consumer may change: the host passes them once through
 * `V2LabelsProvider`; without it the neutral words above are used. Components never branch on the consumer.
 */
/** Record terms used as headings and switch labels. */
/** `deal` is the singular of `deals`: counts and status lines use both, lower-cased ("1 opportunity", "No opportunities"). */
export type V2Terms = Readonly<{ pipeline: string; leads: string; deals: string; deal: string }>;
export type V2Labels = Readonly<{ desk: string; menu: string; queues: Record<MailQueue | MailList, string>; sections: Record<V2Section, string>; terms: V2Terms }>;
export type V2LabelsInput = Readonly<{ desk?: string; menu?: string; queues?: Partial<Record<MailQueue | MailList, string>>; sections?: Partial<Record<V2Section, string>>; terms?: Partial<V2Terms> }>;
export const defaultV2Labels: V2Labels = {
  desk: 'Desk', menu: 'Menu', queues: queueLabel, sections: sectionLabel, terms: { pipeline: 'Pipeline', leads: 'Leads', deals: 'Deals', deal: 'Deal' },
};
const V2LabelsContext = createContext<V2Labels>(defaultV2Labels);
export function V2LabelsProvider({ labels, children }: { labels?: V2LabelsInput; children: ReactNode }) {
  const value: V2Labels = {
    desk: labels?.desk ?? defaultV2Labels.desk,
    menu: labels?.menu ?? defaultV2Labels.menu,
    queues: { ...defaultV2Labels.queues, ...labels?.queues },
    sections: { ...defaultV2Labels.sections, ...labels?.sections },
    terms: { ...defaultV2Labels.terms, ...labels?.terms },
  };
  return <V2LabelsContext.Provider value={value}>{children}</V2LabelsContext.Provider>;
}
export const useV2Labels = () => useContext(V2LabelsContext);

export function mailCountText(count: DeskCount): string {
  if (count.state === 'unknown') return '';
  return count.state === 'at_least' ? `${count.value}+` : String(count.value);
}

export type V2Layout = 'mail' | 'records' | 'table' | 'projects';
type V2Frame = Readonly<{ layout: V2Layout; phoneView: V2PhoneView }>;
const V2WindowContext = createContext<((frame: V2Frame) => void) | null>(null);

/**
 * The one V2 window. The host draws it once, around every V2 page,
 * with its composed sidebar (the web app: `WorkspaceSidebar` from the modules and the consumer profile), so the sidebar
 * survives page changes. Each page's `V2Shell` reports its columns and phone step; `layout` and `phoneView` here are
 * only the first frame, before the page reports (server render).
 */
export function V2Window({ sidebar, layout = 'mail', phoneView = 'list', phoneStep, children }: {
  sidebar: ReactNode; layout?: V2Layout; phoneView?: V2PhoneView;
  /** The host's own phone step, over the page's report: the menu address shows the sidebar. */
  phoneStep?: V2PhoneView;
  children: ReactNode;
}) {
  const [frame, setFrame] = useState<V2Frame>({ layout, phoneView });
  const report = useCallback((next: V2Frame) => {
    setFrame((previous) => previous.layout === next.layout && previous.phoneView === next.phoneView ? previous : next);
  }, []);
  return (
    <V2WindowContext.Provider value={report}>
      {/* Column widths come from styles/window.css (`--v2-columns`), so the folds at 1180 and 760 px stay in CSS. */}
      <SplitView columns="var(--v2-columns)" className={`v2-desk v2-layout-${frame.layout}`} data-phone-view={phoneStep ?? frame.phoneView}>
        {sidebar}
        {children}
      </SplitView>
    </V2WindowContext.Provider>
  );
}

export type V2ShellProps = {
  /** `mail`: list, reader and inspector; `records`: list and detail. */
  layout: V2Layout;
  phoneView: V2PhoneView;
  children: ReactNode;
};

/** A page's columns inside the host's `V2Window`: it reports the layout and phone step and draws no sidebar. */
export function V2Shell({ layout, phoneView, children }: V2ShellProps) {
  const report = useContext(V2WindowContext);
  if (!report) throw new Error('V2Shell outside V2Window: the host draws the window and its sidebar once');
  useLayoutEffect(() => report({ layout, phoneView }), [report, layout, phoneView]);
  return <>{children}</>;
}

/** The grey initials circle; the product shows no photos. */
export function Monogram({ initials, size = 'large' }: { initials: string; size?: 'large' | 'small' }) {
  return (
    <Avatar aria-hidden className={size === 'large' ? 'size-20' : 'size-7'}>
      <AvatarFallback className={size === 'large' ? 'bg-muted-foreground text-3xl font-medium text-background' : 'bg-muted-foreground text-xs font-semibold text-background'}>
        {initials}
      </AvatarFallback>
    </Avatar>
  );
}

export function initialsOf(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase() ?? '').join('');
}

/** Phone only: one step up the stack. Hidden by layout at desktop widths. */
export function PhoneBack({ onBack, label }: { onBack?: () => void; label: string }) {
  return (
    <Button variant="link" className="v2-phone-back v2-back hidden h-auto justify-start gap-1 px-0 text-base [@media(max-width:760px)]:inline-flex" onClick={onBack}>
      <ChevronLeft aria-hidden />
      {label}
    </Button>
  );
}
