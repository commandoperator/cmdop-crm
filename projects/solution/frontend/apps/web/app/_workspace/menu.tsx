'use client';

// The menu address. On the phone the window shows only the sidebar
// (WorkspaceNavProvider sets the phone step from the address); at desktop widths the sidebar is already there, so the
// page itself is a quiet "choose a place".
import { NoSelection } from '@djangocfg/ui-core/components';
import { V2Shell } from '@reforms-crm/ui';

export function WorkspaceMenu() {
  return (
    <V2Shell layout="records" phoneView="queues">
      <section className="v2-list v2-pane" aria-label="Menu">
        <NoSelection>Choose a place on the left.</NoSelection>
      </section>
    </V2Shell>
  );
}
