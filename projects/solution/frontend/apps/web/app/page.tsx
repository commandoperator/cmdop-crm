import { redirect } from 'next/navigation';

import { crmPaths } from './_lib/routes';

// The site root is not a page of its own: the desk is home.
export default function Home() {
  redirect(crmPaths.projects());
}
