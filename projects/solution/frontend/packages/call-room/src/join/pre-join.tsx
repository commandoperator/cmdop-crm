import { useId, type FormEvent, type ReactNode } from 'react';
import { Button, Input, Label } from '@djangocfg/ui-core/components';
import { Mic, MicOff, Video, VideoOff } from 'lucide-react';
import { guestFormProblem } from '../door';
import { DoorFrame } from './door-frame';

export type GuestForm = Readonly<{ name: string; email: string; phone: string }>;
export type MicChoice = Readonly<{ id: string; label: string }>;

const problemWords = {
  name: 'Enter your name.', email: 'Enter an e-mail address we can reach you at.', phone: 'Check the phone number, or leave it empty.',
} as const;

/** A personal link before the server answers: one button, no form (the link already names the person). */
export function InviteStep({ brand, title, busy, onContinue }: Readonly<{ brand: string; title: string; busy?: boolean; onContinue: () => void }>) {
  return (
    <DoorFrame brand={brand}>
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <p className="text-muted-foreground">You are invited to a video call.</p>
      <Button size="lg" className="mt-2 w-full" disabled={busy} onClick={onContinue}>{busy ? 'Opening…' : 'Continue'}</Button>
    </DoorFrame>
  );
}

/**
 * A general link: name and e-mail (so the host can add you to People afterwards), phone optional, the human check the
 * host puts in `challenge` (Turnstile). Checked here as the server checks it; the server still decides.
 */
export function GuestFormStep({ brand, title, form, onChange, challenge, busy, showProblem, onContinue }: Readonly<{
  brand: string; title: string; form: GuestForm; onChange: (form: GuestForm) => void; challenge?: ReactNode;
  busy?: boolean; showProblem?: boolean; onContinue: () => void;
}>) {
  const id = useId();
  const problem = guestFormProblem(form);
  const submit = (event: FormEvent) => { event.preventDefault(); if (!problem) onContinue(); };
  return (
    <DoorFrame brand={brand}>
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <p className="text-muted-foreground">Tell the host who you are.</p>
      <form className="grid w-full gap-3 text-left" onSubmit={submit} noValidate>
        <div className="grid gap-1.5">
          <Label htmlFor={`${id}-name`}>Your name</Label>
          <Input id={`${id}-name`} autoComplete="name" maxLength={80} value={form.name} onChange={(event) => onChange({ ...form, name: event.target.value })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor={`${id}-email`}>E-mail</Label>
          <Input id={`${id}-email`} type="email" autoComplete="email" maxLength={254} value={form.email} onChange={(event) => onChange({ ...form, email: event.target.value })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor={`${id}-phone`}>Phone <span className="font-normal text-muted-foreground">(optional)</span></Label>
          <Input id={`${id}-phone`} type="tel" autoComplete="tel" maxLength={32} value={form.phone} onChange={(event) => onChange({ ...form, phone: event.target.value })} />
        </div>
        {challenge}
        {showProblem && problem ? <p role="alert" className="text-sm text-destructive">{problemWords[problem]}</p> : null}
        <Button type="submit" size="lg" className="mt-1 w-full" disabled={busy || Boolean(problem)}>{busy ? 'Checking…' : 'Continue'}</Button>
      </form>
    </DoorFrame>
  );
}

/**
 * The device check before entering: a greeting by name, your camera preview (off by default), microphone on/off and
 * choice (ranked by mic/rank.ts, the remembered one first), Join. No consent click and no recording notice for the guest
 *.
 */
export function ReadyStep({ brand, name, preview, micOn, camOn, mics = [], micId, onMic, onCamera, onPickMic, busy, onJoin }: Readonly<{
  brand: string; name: string | null; preview?: ReactNode; micOn: boolean; camOn: boolean;
  mics?: readonly MicChoice[]; micId?: string; onMic: () => void; onCamera: () => void; onPickMic?: (id: string) => void;
  busy?: boolean; onJoin: () => void;
}>) {
  const id = useId();
  return (
    <DoorFrame brand={brand}>
      <h1 className="text-2xl font-semibold tracking-tight">{name ? `Hello, ${name}` : 'Hello'}</h1>
      <div className="relative grid aspect-video w-full place-items-center overflow-hidden rounded-xl bg-neutral-900 text-sm text-white/80">
        {camOn && preview ? preview : <span>Camera is off</span>}
      </div>
      <div className="flex justify-center gap-3">
        <Button variant={micOn ? 'secondary' : 'destructive'} size="icon" className="size-12 rounded-full" aria-pressed={!micOn}
          aria-label={micOn ? 'Mute' : 'Unmute'} onClick={onMic}>{micOn ? <Mic aria-hidden /> : <MicOff aria-hidden />}</Button>
        <Button variant="secondary" size="icon" className="size-12 rounded-full" aria-pressed={camOn}
          aria-label={camOn ? 'Turn camera off' : 'Turn camera on'} onClick={onCamera}>{camOn ? <Video aria-hidden /> : <VideoOff aria-hidden />}</Button>
      </div>
      {mics.length > 1 && onPickMic ? (
        <div className="grid w-full gap-1.5 text-left">
          <Label htmlFor={`${id}-mic`}>Microphone</Label>
          <select id={`${id}-mic`} className="h-10 rounded-md border border-input bg-background px-3 text-sm" value={micId} onChange={(event) => onPickMic(event.target.value)}>
            {mics.map((mic) => <option key={mic.id} value={mic.id}>{mic.label}</option>)}
          </select>
        </div>
      ) : null}
      <Button size="lg" className="w-full" disabled={busy} onClick={onJoin}>{busy ? 'Joining…' : 'Join call'}</Button>
    </DoorFrame>
  );
}
