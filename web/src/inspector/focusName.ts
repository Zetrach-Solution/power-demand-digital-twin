// A leaf module: the inspector's own lists import it, and it imports nothing, so a component that moves the focus does not pull in the whole
// frame (its tabs and their routes) through InspectorFrame, nor import the frame that imports it back.

/** The id of the inspector's name heading (InspectorFrame). */
export const INSPECTOR_NAME_ID = "inspector-name";

/**
 * Moves the focus to the inspector's station name once React has drawn the new station (WCAG 2.2 SC 2.4.3). For a pick from one of the inspector's own lists, whose button leaves
 * the page in the same render; never for a pick on the map, whose keys keep the focus there. A phone's sheet at its peek is closed, so the focus is not moved into it.
 */
export function focusInspectorName() {
  requestAnimationFrame(() => {
    const name = document.getElementById(INSPECTOR_NAME_ID);
    if (!name || name.closest('[data-snap="peek"]')) return;
    name.focus();
  });
}
