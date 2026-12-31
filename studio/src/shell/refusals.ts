/** The sentence for `unauthorized`: the route found no session cookie on this tab. */
export const SIGNED_OUT =
  "This tab is no longer signed in to the Studio, so nothing was read or changed. Run `citizen studio` again to sign in.";

/**
 * The words for a refused request: the signed-out sentence, a page's own sentence for a code it
 * knows, or the error's text as it came.
 */
export function refusalText(error: unknown, sentences: Record<string, string> = {}, fallback = "The request failed."): string {
  const code = error instanceof Error ? error.message : "";
  if (code === "unauthorized") return SIGNED_OUT;
  return sentences[code] ?? (code || fallback);
}
