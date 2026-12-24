/**
 * The TipTap document as the plain text that is sent (what you see is exactly what arrives).
 *
 * Line for line as the editor shows it: each paragraph is one line, an empty paragraph an empty line, a soft break a
 * new line; list items keep a visible marker ("- ", "1. "), nested items are indented; quotes keep "> ". Bold and
 * italic carry no marks in plain text, so the words stay and the stars never reach the recipient. A pure function of
 * the document JSON, so the same rule can move to the server with phase B.
 */
export type DocNode = Readonly<{
  type?: string;
  text?: string;
  attrs?: Readonly<Record<string, unknown>>;
  content?: readonly DocNode[];
}>;

function inline(node: DocNode): string {
  if (node.type === 'text') return node.text ?? '';
  if (node.type === 'hardBreak') return '\n';
  if (node.type === 'mention') return `@${String(node.attrs?.label ?? node.attrs?.id ?? '')}`;
  return (node.content ?? []).map(inline).join('');
}

function lines(node: DocNode, indent: string): string[] {
  const children = node.content ?? [];
  switch (node.type) {
    case 'doc':
      return children.flatMap((child) => lines(child, indent));
    case 'paragraph':
    case 'heading':
    case 'codeBlock':
      return inline(node).split('\n').map((line) => indent + line);
    case 'blockquote':
      return children.flatMap((child) => lines(child, '')).map((line) => `${indent}> ${line}`.trimEnd());
    case 'bulletList':
    case 'orderedList': {
      const first = Number(node.attrs?.start ?? 1);
      return children.flatMap((item, index) => {
        const marker = node.type === 'orderedList' ? `${first + index}. ` : '- ';
        const [head = '', ...rest] = (item.content ?? []).flatMap((child) => lines(child, ''));
        const pad = ' '.repeat(marker.length);
        return [indent + marker + head, ...rest.map((line) => indent + pad + line)];
      });
    }
    case 'horizontalRule':
      return [`${indent}---`];
    default:
      return children.length > 0 ? children.flatMap((child) => lines(child, indent)) : [indent + inline(node)];
  }
}

export function docToPlain(doc: DocNode): string {
  const out = lines(doc, '');
  // An editor always holds at least one paragraph; trailing empty ones are where the caret was, not text.
  while (out.length > 0 && out[out.length - 1]!.trim() === '') out.pop();
  return out.join('\n');
}
