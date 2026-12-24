// How a person answers a lead outside the CRM: the channel they asked for, and links the reader's own programs open.
const channelNames: Readonly<Record<string, string>> = { email: 'email', phone: 'phone', telegram: 'Telegram', whatsapp: 'WhatsApp' };
/** Links into the reader's own mail program or messenger, the wanted channel first. The CRM sends nothing. */
export function replyLinks(detail: { contactChannel: string; contactHandle: string; intakePhone: string; replySubject: string; replyText: string }, email: string, about: string) {
  const found: { channel: string; label: string; href: string }[] = [];
  // A prepared answer goes along where the program takes a text. A very long link may fail to open, so then only Copy has it.
  const text = encodeURIComponent(detail.replyText.trim().replace(/\r?\n/g, '\r\n')), fits = text.length > 0 && text.length <= 8000;
  const subject = encodeURIComponent(detail.replySubject.trim() || (about ? `Re: ${about}` : 'Re: your inquiry'));
  const to = email.trim(), handle = detail.contactHandle.trim();
  const name = /^(?:https:\/\/t\.me\/|@)?([A-Za-z][A-Za-z0-9_]{4,31})$/.exec(handle)?.[1];
  if (detail.contactChannel === 'telegram' && name) found.push({ channel: 'telegram', label: 'Open Telegram', href: `https://t.me/${name}` });
  const digits = (detail.contactChannel === 'whatsapp' && handle ? handle : detail.intakePhone).replace(/[\s().-]/g, '');
  if (/^\+[1-9]\d{6,14}$/.test(digits)) {
    if (detail.contactChannel === 'whatsapp') found.push({ channel: 'whatsapp', label: 'Open WhatsApp', href: `https://wa.me/${digits.slice(1)}${fits ? `?text=${text}` : ''}` });
    found.push({ channel: 'phone', label: 'Call', href: `tel:${digits}` });
  }
  if (/^[^\s@<>,;:"()?&%]+@[^\s@<>,;:"()?&%]+\.[^\s@<>,;:"()?&%]+$/.test(to))
    found.push({ channel: 'email', label: 'Reply by mail', href: `mailto:${to}?subject=${subject}${fits ? `&body=${text}` : ''}` });
  return found.sort((a, b) => Number(b.channel === detail.contactChannel) - Number(a.channel === detail.contactChannel))
    .map(({ label, href }) => ({ label, href }));
}
/** "vehicleUrl" reads "Vehicle url": the form's own words, never interpreted. */
export const factLabel = (key: string) => (key[0]!.toUpperCase() + key.slice(1)).replace(/([a-z0-9])([A-Z])/g, (_, a: string, b: string) => `${a} ${b.toLowerCase()}`);
export function wantedChannel({ contactChannel, contactHandle }: { contactChannel: string; contactHandle: string }) {
  return contactChannel ? [channelNames[contactChannel] ?? contactChannel, contactHandle].filter(Boolean).join(' · ') : undefined;
}
/** A form's key as people read it: "vehicle_enquiry" is "Vehicle enquiry". Text with spaces stays as it is. */
export const plainWords = (key: string) => /^[a-z0-9]+(?:[_-][a-z0-9]+)*$/.test(key) ? (key[0]!.toUpperCase() + key.slice(1)).replace(/[_-]/g, ' ') : key;
