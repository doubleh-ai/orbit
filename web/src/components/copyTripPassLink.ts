export async function copyTripPassLink(url: string): Promise<boolean> {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(url);
      return true;
    }
  } catch {
    // Fall through to selection-based copying on hosts without Clipboard API permission.
  }
  const previousFocus = document.activeElement;
  const text = document.createElement("textarea");
  text.value = url;
  text.readOnly = true;
  text.className = "trip-copy-buffer";
  document.body.append(text);
  try {
    text.select();
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    text.remove();
    if (previousFocus instanceof HTMLElement) previousFocus.focus();
  }
}
