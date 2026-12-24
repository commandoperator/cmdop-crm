import { V2Shell } from '@reforms-crm/ui';

/** The one answer at a section address the host cannot draw (not shipped, not named, not granted). */
export function SectionUnavailable() {
  return (
    <V2Shell layout="records" phoneView="list">
      <section className="v2-list v2-pane" aria-label="Section">
        <p role="status" className="v2-quiet" style={{ padding: 24 }}>This section is not available here.</p>
      </section>
      <article className="v2-reader" aria-label="Section detail" />
    </V2Shell>
  );
}
