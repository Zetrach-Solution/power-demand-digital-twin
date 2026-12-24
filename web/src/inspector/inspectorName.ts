/** The id of the inspector's station name, the heading `InspectorFrame` draws. */
export const INSPECTOR_NAME_ID = "inspector-name";

/**
 * Moves the focus to the inspector's station name once React has drawn the new station (WCAG 2.2 SC 2.4.3). For a pick from one of the inspector's own lists, whose button leaves
 * the page in the same render; never for a pick on the map, whose keys keep the focus there. A phone's sheet at its peek is closed, so the focus is not moved into it.
 * A module of its own, so that the lists that call it do not import the inspector's frame, which imports them.
 */
export function focusInspectorName() {
  requestAnimationFrame(() => {
    const name = document.getElementById(INSPECTOR_NAME_ID);
    if (!name || name.closest('[data-snap="peek"]')) return;
    name.focus();
  });
}
