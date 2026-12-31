import assert from "node:assert/strict";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { ContextHistogram } from "../src/pages/sessions/ContextCharts.tsx";
import { bucketBand, type Bucket } from "../src/pages/sessions/sessionsModel.ts";

const LINES = { warn: 160_000, limit: 400_000 };
const bucket = (from: number, to: number | null, calls = 1): Bucket => ({ from, to, calls });

test("a bucket a line falls inside is mixed, not under the line", () => {
  assert.equal(bucketBand(bucket(150_000, 200_000), LINES), "mixed", "a 175k call sits in this bucket and is over 160k");
  assert.equal(bucketBand(bucket(100_000, 150_000), LINES), "under");
  assert.equal(bucketBand(bucket(200_000, 250_000), LINES), "warn");
  assert.equal(bucketBand(bucket(350_000, 400_000), LINES), "warn");
  assert.equal(bucketBand(bucket(400_000, 450_000), LINES), "limit", "a bucket starting on a line keeps its band");
  assert.equal(bucketBand(bucket(600_000, null), LINES), "limit");
});

test("the histogram marks a line-crossing bucket mixed and says so in its title", () => {
  const html = renderToStaticMarkup(h(ContextHistogram, { buckets: [bucket(100_000, 150_000), bucket(150_000, 200_000, 3)], lines: LINES }));
  assert.match(html, /data-bucket="100000" data-band="under"/);
  assert.match(html, /data-bucket="150000" data-band="mixed"/);
  assert.ok(html.includes("3 calls, across a line"));
});
