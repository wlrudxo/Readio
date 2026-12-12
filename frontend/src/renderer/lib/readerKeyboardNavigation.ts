export function isReaderKeyboardInputTarget(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false;
  const tagName = target.tagName.toLowerCase();
  return (
    target.isContentEditable ||
    tagName === "input" ||
    tagName === "textarea" ||
    tagName === "select" ||
    tagName === "button"
  );
}

export function shouldIgnoreReaderKeyboardNavigation(event: KeyboardEvent) {
  return event.defaultPrevented || isReaderKeyboardInputTarget(event.target);
}
