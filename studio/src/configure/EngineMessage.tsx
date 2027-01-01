import { Code } from "@mantine/core";
import { Fragment } from "react";

export type EngineSpan = { text: string; code: boolean };

/**
 * An engine message split on its backtick-quoted spans, which name commands and paths. An
 * unpaired backtick, or an empty pair, stays as plain text.
 */
export function engineSpans(message: string): EngineSpan[] {
  const spans: EngineSpan[] = [];
  const pattern = /`([^`\n]+)`/g;
  let last = 0;
  for (let match = pattern.exec(message); match; match = pattern.exec(message)) {
    if (match.index > last) spans.push({ text: message.slice(last, match.index), code: false });
    spans.push({ text: match[1], code: true });
    last = match.index + match[0].length;
  }
  if (last < message.length) spans.push({ text: message.slice(last), code: false });
  return spans;
}

/** An engine message as text, with each backtick-quoted span shown as inline code. */
export function EngineMessage({ text }: { text: string }) {
  return <>{engineSpans(text).map((span, index) => span.code
    ? <Code key={index}>{span.text}</Code>
    : <Fragment key={index}>{span.text}</Fragment>)}</>;
}
