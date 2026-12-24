import { useEffect, useRef, type KeyboardEvent, type RefObject } from 'react';
import { LazyMarkdownEditor, type MarkdownEditorHandle } from '@djangocfg/widget-editor/markdown';
import type { Channel } from './channels';
import { docToPlain, type DocNode } from './plain';

export type ComposerProps = {
  channel: Channel;
  /** The editor's own text (Markdown from TipTap); empty for a new draft. */
  source: string;
  /** What is sent now (the host's copy of the last `onChange` body): Review needs text. */
  body: string;
  /** `body`: exactly what is sent (plain text, phase A); `source`: what the editor keeps. */
  onChange?: (body: string, source: string) => void;
  /** The channel's review key; never called for an empty draft. */
  onReview?: () => void;
  /** Esc: fold the composer, keeping the draft. */
  onFold?: () => void;
  /** The textbox's accessible name, e.g. "Reply to Anna Keller". */
  label: string;
  disabled?: boolean;
};

/**
 * The reply's writing surface: django-cfg's TipTap Markdown editor with the channel's keys.
 *
 * Keys, per channel: e-mail (`mod-enter`) keeps Enter for new lines and opens Review on ⌘/Ctrl+Enter, caught before
 * ProseMirror sees it; a messenger (`enter`) opens Review on Enter through the editor's own submit keymap, Shift+Enter
 * is a new line. IME composition never opens Review (inherited from widget-chat's composer, as is the rule that no
 * props are spread onto the editable element).
 */
export function Composer({ channel, source, body, onChange, onReview, onFold, label, disabled }: ComposerProps) {
  const editor = useRef<MarkdownEditorHandle>(null);
  const box = useRef<HTMLDivElement>(null);
  useEditorName(box, label);
  // What the editor shows is the editor's: the host's `source` lags a keystroke or two behind fast typing, and the
  // editor treats any `value` that differs from its text as new content and replaces itself (the caret jumps, letters
  // land at the end). So a `source` the editor itself emitted is not news; only another text is (a draft reloaded
  // from elsewhere), and that one is taken.
  // The editor's own text is read live at render time, so a keystroke that lands between this render and the
  // editor's sync effect is not rolled back either.
  const emitted = useRef<{ last: string; seen: Set<string> }>({ last: source, seen: new Set([source]) });
  const external = !emitted.current.seen.has(source);
  if (external) emitted.current = { last: source, seen: new Set([source]) };
  const live = external ? undefined : (editor.current?.getEditor() as { getMarkdown?: () => string } | null | undefined)?.getMarkdown?.();
  const value = live ?? emitted.current.last;

  const review = () => {
    if (!onReview || !body.trim()) return false;
    onReview();
    return true;
  };
  const keys = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'Escape' && onFold) {
      event.preventDefault();
      event.stopPropagation();
      onFold();
    } else if (channel.reviewKey === 'mod-enter' && event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      event.stopPropagation();
      review();
    }
  };

  return (
    // Capture phase: the keys are decided before ProseMirror's keymap runs on the editable element below.
    <div className="cv-editor" ref={box} onKeyDownCapture={keys}>
      <LazyMarkdownEditor
        ref={editor}
        value={value}
        onChange={(markdown) => {
          // TipTap reports its first parse of the text as a change; only the person's edits are changes.
          if (markdown === emitted.current.last) return;
          emitted.current.last = markdown;
          emitted.current.seen.add(markdown);
          const doc = editor.current?.getEditor()?.getJSON() as DocNode | undefined;
          onChange?.(doc ? docToPlain(doc) : markdown, markdown);
        }}
        onSubmit={channel.reviewKey === 'enter' ? review : undefined}
        disabled={disabled || !onChange}
        showToolbar={channel.formatting}
        placeholder={channel.placeholder}
        minHeight={channel.layout === 'chat' ? 40 : 72}
        filePathChips={false}
        urlChips={false}
        autoFocus
        unstyled
      />
    </div>
  );
}

/**
 * Workaround: the django-cfg MarkdownEditor has no prop for its textbox's accessible name (axe
 * aria-input-field-name). Name it once TipTap has mounted (it loads lazily). Remove when widget-editor takes a label.
 */
function useEditorName(box: RefObject<HTMLDivElement | null>, name: string) {
  useEffect(() => {
    const root = box.current;
    if (!root) return;
    const label = () => {
      const field = root.querySelector('[contenteditable="true"], [role="textbox"]');
      if (field && field.getAttribute('aria-label') !== name) field.setAttribute('aria-label', name);
    };
    label();
    const watch = new MutationObserver(label);
    watch.observe(root, { childList: true, subtree: true });
    return () => watch.disconnect();
  }, [box, name]);
}
