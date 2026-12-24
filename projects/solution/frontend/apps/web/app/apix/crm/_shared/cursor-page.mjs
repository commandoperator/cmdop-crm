import { uuid } from "./private-read.mjs";

/**
 * A page in an order the database knows better than we do (names): every record once, none of them the one before the page.
 * @param {unknown} rows
 * @param {string | null} after
 * @param {unknown} nextCursor
 * @returns {rows is (Record<string, unknown> & { id: string })[]}
 */
export function isNamedPage(rows, after, nextCursor) {
  if (!Array.isArray(rows) || rows.length > 25) return false;
  const seen = new Set([after]);
  for (const row of rows) {
    const id = row?.id;
    if (typeof id !== "string" || !uuid.test(id) || id !== id.toLowerCase() || seen.has(id)) return false;
    seen.add(id);
  }
  return nextCursor === null || (rows.length === 25 && nextCursor === rows[24].id);
}

/**
 * @template {string} Key
 * @param {unknown} rows
 * @param {Key} idField
 * @param {string | null} after
 * @param {unknown} nextCursor
 * @returns {rows is (Record<string, unknown> & Record<Key, string>)[]}
 */
export function isOrderedPage(rows, idField, after, nextCursor) {
  if (!Array.isArray(rows) || rows.length > 25) return false;
  let last = after ?? "";
  for (const row of rows) {
    const id = row?.[idField];
    if (typeof id !== "string" || !uuid.test(id) || id !== id.toLowerCase() || id <= last) return false;
    last = id;
  }
  return nextCursor === null || (rows.length === 25 && nextCursor === last);
}
