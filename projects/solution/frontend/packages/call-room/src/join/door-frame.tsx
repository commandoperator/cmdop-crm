import type { ReactNode } from 'react';

/** The door's page: the consumer's brand on top, one narrow column, nothing else (no app chrome for a guest). */
export function DoorFrame({ brand, children }: Readonly<{ brand: string; children: ReactNode }>) {
  return (
    <main className="cr-door grid min-h-dvh place-items-center bg-background px-4 py-10 text-foreground" aria-label="Call">
      <div className="grid w-full max-w-sm justify-items-center gap-4 text-center">
        <p className="text-sm font-semibold text-muted-foreground">{brand}</p>
        {children}
      </div>
    </main>
  );
}
