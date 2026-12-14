import * as z from "zod";

// Enter and leave Picker with full navigations. The app shell never hosts Google scripts.
export function pickerUrl(projectId: string) {
  return `/google-picker?project=${encodeURIComponent(projectId)}`;
}

// The shared Calendar callback returns to Settings. Keep the destination only
// for this tab and carry no address, Google URL or credentials across consent.
const RETURN_KEY = "tumnis.google-return";
const destination = z.object({
  projectId: z.uuid(),
  connectionId: z.uuid(),
  folder: z.boolean(),
});

export function rememberGoogleReturn(target?: z.infer<typeof destination>) {
  try {
    if (target) sessionStorage.setItem(RETURN_KEY, JSON.stringify(target));
    else sessionStorage.removeItem(RETURN_KEY);
  } catch {
    // Private browsing can disallow storage. The project still links to Picker.
  }
}

export function googleReturn() {
  try {
    const saved = sessionStorage.getItem(RETURN_KEY);
    if (saved) return destination.safeParse(JSON.parse(saved)).data;
  } catch {
    return;
  }
}

/** Even a link from a synced document is outside content. */
export function googleSourceUrl(value: string | null) {
  if (!value) return;
  try {
    const url = new URL(value);
    if (
      url.protocol === "https:" &&
      !url.username &&
      !url.password &&
      (url.origin === "https://docs.google.com" ||
        url.origin === "https://drive.google.com")
    )
      return url.href;
  } catch {
    // Keep the document visible without an external link.
  }
}
