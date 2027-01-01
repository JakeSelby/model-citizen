/** Whether the control that had focus is gone: removed, disabled, or given up to the page body. */
export function focusLost(active: Element | null, body: Element | null): boolean {
  return !active || active === body || !active.isConnected || (active as HTMLButtonElement).disabled === true;
}

/** Focus the first element matching `selector`, only when nothing on the page holds focus. */
export function restoreFocus(selector: string): void {
  if (focusLost(document.activeElement, document.body)) document.querySelector<HTMLElement>(selector)?.focus();
}
