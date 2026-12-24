import { forwardRef, type HTMLAttributes, type Ref } from 'react';

// The window's columns, owned by CRM. Copied from ui-core 2.1.739
// (`components/layout/mac-window`), with CRM class names so ui-core's copy, deprecated in 2.1.740, never meets ours.
// Styles: `styles/columns.css`.

const cx = (...names: (string | undefined | false)[]) => names.filter(Boolean).join(' ');

export interface SplitViewProps extends HTMLAttributes<HTMLDivElement> {
  /** The columns' widths, as `grid-template-columns` (e.g. `"220px 360px 1fr"`). */
  columns: string;
}

/**
 * Sidebar · list · content, and an optional side panel. As tall as the screen (minus `--layout-bar-height`; override
 * with `--v2-split-height`); every column scrolls on its own, never the page. Under 760px it is one column and the
 * page scrolls: mark the columns that step aside there with `narrow="hide"`.
 */
export const SplitView = forwardRef<HTMLDivElement, SplitViewProps>(({ columns, className, style, ...props }, ref) => (
  <div ref={ref} className={cx('v2-split', className)} style={{ gridTemplateColumns: columns, ...style }} {...props} />
));
SplitView.displayName = 'SplitView';

export interface PaneProps extends HTMLAttributes<HTMLElement> {
  as?: 'section' | 'article' | 'aside' | 'main' | 'div';
  /** Under 760px (one column): `hide` steps this column aside. */
  narrow?: 'show' | 'hide';
}

/** A column whose head (a ui-core `WindowToolbar`, filters) stays put while its `PaneScroll` body scrolls. */
export const Pane = forwardRef<HTMLElement, PaneProps>(({ as: Tag = 'section', narrow, className, ...props }, ref) => (
  <Tag ref={ref as Ref<HTMLDivElement>} data-narrow={narrow} className={cx('v2-pane', className)} {...props} />
));
Pane.displayName = 'Pane';

/** The scrolling body of a `Pane`. It takes focus, so text-only content scrolls with the arrow keys. */
export const PaneScroll = forwardRef<HTMLDivElement, HTMLAttributes<HTMLDivElement>>(({ className, tabIndex = 0, ...props }, ref) => (
  <div ref={ref} tabIndex={tabIndex} className={cx('v2-pane-scroll', className)} {...props} />
));
PaneScroll.displayName = 'PaneScroll';
