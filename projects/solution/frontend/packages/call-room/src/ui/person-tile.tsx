import type { ReactNode } from 'react';
import { MicOff } from 'lucide-react';

export function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase() ?? '').join('') || '?';
}

/** One person on the stage: their video when the binding draws it, else their initials; name and a muted mic. */
export function PersonTile({ name, micOn, speaking, video, label, size = 'large' }: Readonly<{
  name: string; micOn: boolean; speaking?: boolean; video?: ReactNode; label?: string; size?: 'large' | 'small';
}>) {
  return (
    <figure
      className={`cr-tile relative grid h-full min-h-0 w-full place-items-center overflow-hidden rounded-xl bg-neutral-800 text-white ${speaking ? 'ring-2 ring-primary' : ''}`}
      aria-label={label ?? name}
    >
      {video ?? (
        <span aria-hidden className={`grid place-items-center rounded-full bg-neutral-600 font-semibold ${size === 'large' ? 'size-24 text-3xl' : 'size-10 text-sm'}`}>
          {initials(name)}
        </span>
      )}
      <figcaption className="absolute bottom-2 left-2 flex max-w-[calc(100%-1rem)] items-center gap-1 rounded-md bg-black/55 px-2 py-0.5 text-xs">
        {micOn ? null : <><MicOff aria-hidden className="size-3" /><span className="sr-only">Muted, </span></>}
        <span className="truncate">{name}</span>
      </figcaption>
    </figure>
  );
}
