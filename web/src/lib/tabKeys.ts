/**
 * The tab row's key rule (the WAI-ARIA Authoring Practices Tabs pattern): Arrow Right and Left move to the next and previous tab and wrap, Home goes to the first and End to the last.
 * It returns the index of the tab to select, or null for any other key (the key is then left to the browser). One rule for every tab row: the inspector's and the route rows'.
 */
export function nextTab(key: string, index: number, count: number): number | null {
  if (count <= 0) return null;
  const i = Math.min(Math.max(index, 0), count - 1);
  if (key === "ArrowRight") return (i + 1) % count;
  if (key === "ArrowLeft") return (i + count - 1) % count;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
}
