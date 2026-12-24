import type { DealDetail } from '../_lib/api/generated/models/dealDetail.zod';

/** The newest move can be taken back, once; an older one says it was undone or nothing. */
export function undoOf(history: DealDetail['history'], index: number, mayUndo: (from: string, to: string) => boolean) {
  const event = history[index]!;
  if (history.some(other => other.reverses === event.id)) return 'undone' as const;
  const newest = history.every(other => other.id <= event.id);
  return newest && event.fromStage && mayUndo(event.fromStage, event.toStage) ? 'ready' as const : undefined;
}
