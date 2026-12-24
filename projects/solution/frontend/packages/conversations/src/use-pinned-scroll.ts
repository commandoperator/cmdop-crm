// Hold-the-bottom adapted from django-cfg @djangocfg/widget-chat 0.1.85, src/chat/primitives/transcript/use-hold-bottom.ts
// (MIT, © 2025 Reforms.ai, see LICENSE.widget-chat). Changed: widget-chat follows through the `use-stick-to-bottom`
// engine (a damped spring, for streamed text); a conversation of e-mails does not stream, so here following is an
// instant pin, and the same listener also reports whether the reader is at the bottom (for "Jump to latest").
//
// What it keeps from the original: the reader's intent is read from scroll events EXCEPT inside a settle window opened
// by a field gaining or losing focus or by the visual viewport changing (those scrolls are the browser's); when the
// scroller or its content changes size and the reader was at the bottom, they are taken back to it.

import { useCallback, useEffect, useRef, useState } from 'react';
import { PIN_THRESHOLD, SETTLE_MS, nextPinned } from './pin';

const isField = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement && (target.matches('textarea, input, select') || target.isContentEditable);

export type PinnedScroll = {
  /** The SCROLLER. */
  scroller: (node: HTMLDivElement | null) => void;
  /** The element around the rows: what grows when a message arrives. */
  content: (node: HTMLDivElement | null) => void;
  /** False while the reader is up in the history. */
  pinned: boolean;
  toBottom: () => void;
};

/**
 * @param start where a newly opened conversation sits: at its newest message (`end`, a messenger) or at its top.
 * @param key changes when another conversation opens; the position is decided again.
 */
export function usePinnedScroll(start: 'start' | 'end', key: string): PinnedScroll {
  const [scrollNode, setScrollNode] = useState<HTMLDivElement | null>(null);
  const [contentNode, setContentNode] = useState<HTMLDivElement | null>(null);
  const [pinned, setPinned] = useState(true);
  const intent = useRef(start === 'end');

  const toBottom = useCallback(() => {
    if (!scrollNode) return;
    scrollNode.scrollTop = scrollNode.scrollHeight;
    intent.current = true;
    setPinned(true);
  }, [scrollNode]);

  // A newly opened conversation: at its newest message or at its top, after layout (a phone reader gets its height
  // in the same frame).
  useEffect(() => {
    if (!scrollNode) return;
    intent.current = start === 'end';
    const frame = requestAnimationFrame(() => {
      scrollNode.scrollTop = start === 'end' ? scrollNode.scrollHeight : 0;
      setPinned(start === 'end' || scrollNode.scrollHeight <= scrollNode.clientHeight + PIN_THRESHOLD);
    });
    return () => cancelAnimationFrame(frame);
  }, [scrollNode, start, key]);

  useEffect(() => {
    if (!scrollNode || typeof ResizeObserver === 'undefined') return;
    const node = scrollNode;
    let settleUntil = 0;
    const settling = () => performance.now() < settleUntil;
    const metrics = () => ({ scrollHeight: node.scrollHeight, scrollTop: node.scrollTop, clientHeight: node.clientHeight });
    const follow = () => {
      if (intent.current) node.scrollTop = node.scrollHeight;
    };
    const open = () => { settleUntil = performance.now() + SETTLE_MS; };
    const onScroll = () => {
      intent.current = nextPinned(intent.current, metrics(), settling());
      setPinned(intent.current);
    };
    const onFocus = (event: FocusEvent) => {
      if (!isField(event.target)) return;
      open();
      follow();
    };
    const onViewport = () => { open(); follow(); };
    node.addEventListener('scroll', onScroll, { passive: true });
    document.addEventListener('focusin', onFocus);
    document.addEventListener('focusout', onFocus);
    const viewport = window.visualViewport;
    viewport?.addEventListener('resize', onViewport);
    const observer = new ResizeObserver(follow);
    observer.observe(node);
    if (contentNode) observer.observe(contentNode);
    return () => {
      node.removeEventListener('scroll', onScroll);
      document.removeEventListener('focusin', onFocus);
      document.removeEventListener('focusout', onFocus);
      viewport?.removeEventListener('resize', onViewport);
      observer.disconnect();
    };
  }, [scrollNode, contentNode]);

  return { scroller: setScrollNode, content: setContentNode, pinned, toBottom };
}
