type Stamp = { iso: string; label: string; order?: string };

const messageDate = new Intl.DateTimeFormat(undefined, {
  year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', timeZoneName: 'short',
});

// Group only the rows visible in this queue, card or brief section. Number
// matching times in saved list order even when the brief sorts by due date.
export function stampConversations<T extends object>(
  rows: readonly T[], summaries: ReadonlyMap<string, { latestMessageAt?: string }>,
  source: (row: T) => string, label: (row: T) => string[],
): readonly (T & { stamp?: Stamp })[] {
  if (rows.length < 2) return rows;
  const keys = new Map(rows.map(row => [
    source(row), JSON.stringify(label(row).map(part => part.trim().normalize().replace(/\s+/g, ' '))),
  ]));
  const groups = new Map<string, { id: string; at: string }[]>();
  for (const [id, summary] of summaries) {
    const key = keys.get(id);
    if (key === undefined || !summary.latestMessageAt) continue;
    const group = groups.get(key);
    const saved = { id, at: summary.latestMessageAt };
    if (group) group.push(saved);
    else groups.set(key, [saved]);
  }
  const stamps = new Map<string, Stamp>();
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    const times = new Map<string, Stamp[]>();
    for (const { id, at } of group) {
      const date = new Date(at);
      const stamp = { iso: date.toISOString(), label: messageDate.format(date) };
      stamps.set(id, stamp);
      const tie = times.get(stamp.label);
      if (tie) tie.push(stamp);
      else times.set(stamp.label, [stamp]);
    }
    for (const tie of times.values()) {
      if (tie.length > 1) tie.forEach((stamp, i) => { stamp.order = (i + 1) + ' of ' + tie.length; });
    }
  }
  return rows.map(row => {
    const stamp = stamps.get(source(row));
    return stamp ? { ...row, stamp } : row;
  });
}
