# Studio accessibility audit

The Studio targets WCAG 2.2 AA at every width from 320 CSS pixels up, in the light and dark themes.
This page records how that is checked, what the checks found, and what is still unverified.

## Automated checks

`tests/test_studio_accessibility_browser.py` drives headless Chrome over the served Studio and runs
the rule set in `tests/studio_a11y_checks.js` on every routed screen: Home, Sessions, the seven
Harness pages (Rules, Stances, Skills, Hooks, Roles, Workflows, Sources), the Hooks Safety log,
Routines, Changes, Evals, a run page, Trends and Baseline, and the Settings tab of each Harness
page, which mounts only when chosen. Each screen is checked at 320, 390 and 1280 pixels wide in both
themes. These populated states are checked the same way, each served from a committed fixture under
`studio/tests/fixtures/` through one fetch stub, except Sessions, which reads transcripts seeded
into the test home:

- Trends, Rules and Sessions with their charts, tables and legends;
- on Evals: compare, the hook matrix, a paid tier's analysis, native acceptance progress, and a
  live replay with its progress table, result table and engine analysis;
- a run page with its exact command, cases and case evidence, and the definitive evaluation's
  engine row, layer scorecard and judge;
- Changes with a real draft loaded, its draft-test verdicts, the apply review and the apply result;
- the Hooks Safety log with an apply entry, its rollback preview, the engine's busy refusal of a
  rollback, and a completed rollback's result;
- the replay launch's spend preview, with its exploratory alert and resolved target revisions.

Engine payloads are the files the frontend unit tests read; the other states are in
`a11y-states.json`, each entry naming the unit test or response type it is copied from. The stub
refuses any POST outside an allow-list of reads and the test fails on a refusal, so no audit starts
real work. The rules are hand-written because axe-core is MPL-2.0 and the repository takes no copyleft
dependency. The `studio-e2e` workflow runs the module with `STUDIO_E2E=1`, so a runner without
Chrome fails it instead of skipping it; the plain unit-suite run reaches it wherever Chrome exists.

| Rule | Success criterion |
|---|---|
| Page scrolls sideways at 320 px; the widest offending element is named | 1.4.10 Reflow |
| Text, SVG text by its `fill` and `fill-opacity`, a field's value and an empty field's placeholder against the composited background: 4.5:1, or 3:1 for large text, with no rounding | 1.4.3 Contrast |
| Field boundary or fill against its surroundings, 3:1 | 1.4.11 Non-text contrast |
| A colour the checker cannot decide (an image or gradient behind it) is reported, not passed | 1.4.3, 1.4.11 |
| Every control has an accessible name; a content-named control's name, and a labelled field's name, contain the visible text or label | 4.1.2, 2.5.3 |
| Targets are 24 by 24 px or spaced 24 px apart, inline links excepted | 2.5.8 Target size |
| One main landmark, all content inside a landmark, one `h1`, no skipped heading level | 1.3.1, 2.4.6 |
| ARIA references resolve; images, canvases and progress bars are named | 1.1.1, 4.1.2 |
| A scrolling region is a Tab stop, with a name on a region or landmark role | 2.1.1, 4.1.2 |
| Trend chart labels are at least 11 px as drawn, at every width; a phone scrolls the chart inside its region | 1.4.4, 1.4.10 |
| `Tab` from the skip link reaches every focusable control (compared as sets) and leaves the page; each stop's look changes from its unfocused state, by a ring of 3:1 against what it paints over that clipping ancestors leave at least half of, or a shadow of 3:1, and is not covered. Walked at 320 px light and 1280 px dark, and on each populated state, reports included, at 320 px light | 2.1.1, 2.1.2, 2.4.7, 2.4.11 |

Two planted-defect tests prove the rules fire before the real screens are trusted: one plants a
defect for every rule the checker can report, and asserts that list against the checker's own
source, and the other plants a clipped ring, a static shadow, a covered control, a skipped control
and a control that keeps `Tab`.

Two platform-only checks outside the audit follow the same opt-in pattern as `STUDIO_E2E`. With
`STUDIO_NETNS=1`, a Linux host that cannot run the target sync's network-namespace probe fails it
instead of skipping; the `test` job in `ci.yml` sets it (`STUDIO_NETNS=1 python3 -m unittest
test_studio_targets` from `tests/`). With `STUDIO_HELPER_BUILD=1`, the real presence helper build
compiles and signs the helper, and fails on a host that is not macOS with the developer tools;
without it the build is skipped everywhere. The macOS leg of `studio-qualification` runs it
(`STUDIO_HELPER_BUILD=1 python3 -m unittest test_presence_helper.RealBuild` from `tests/`).

## Token contrast

Measured from the tokens in `studio/src/styles.css`. In `studio/src/theme.ts` a Mantine palette
name (`red`, `teal`, `yellow`, `gray` and the rest) given to a component's `color` or `c` resolves to
these tokens, as do the palette's text, light, outline and filled variables and the placeholder
colour. A numbered shade such as `red.7` used directly as a CSS variable still draws Mantine's own
palette; no Studio component does that today, and the rendered checks would report one that fell
under AA.

| Pair | Use | Floor | Light | Dark |
|---|---|---|---|---|
| ink-primary on surface-canvas | body text | 4.5:1 | 13.83:1 | 15.85:1 |
| ink-primary on surface-raised | body text | 4.5:1 | 14.77:1 | 13.93:1 |
| ink-secondary on surface-canvas | secondary text | 4.5:1 | 6.03:1 | 9.49:1 |
| ink-secondary on surface-raised | secondary text | 4.5:1 | 6.44:1 | 8.34:1 |
| primary on surface-raised | links, eyebrow | 4.5:1 | 7.06:1 | 9.62:1 |
| primary on surface-canvas | links | 4.5:1 | 6.61:1 | 10.95:1 |
| primary on primary-wash | current page, info | 4.5:1 | 6.26:1 | 7.11:1 |
| primary-foreground on primary | filled primary | 4.5:1 | 7.06:1 | 9.22:1 |
| success on success-wash | success | 4.5:1 | 6.43:1 | 7.76:1 |
| warning on warning-wash | warning, stale | 4.5:1 | 6.27:1 | 7.66:1 |
| danger on danger-wash | danger, refused | 4.5:1 | 5.45:1 | 7.29:1 |
| ink-secondary on primary-wash | neutral on wash | 4.5:1 | 5.72:1 | 6.17:1 |
| control-border on surface-raised | control boundary | 3:1 | 3.73:1 | 5.10:1 |
| control-border on surface-canvas | control boundary | 3:1 | 3.50:1 | 5.80:1 |
| primary on surface-raised | focus ring | 3:1 | 7.06:1 | 9.62:1 |
| primary on surface-canvas | focus ring | 3:1 | 6.61:1 | 10.95:1 |

## Six flows

| Flow | Keyboard | Screen reader |
|---|---|---|
| 1. Open the Studio | Passed 2026-11-30: the skip link is the first stop and moves focus into the page; every area is in the navigation with its current state. Automated: every screen's controls reached by `Tab` with visible focus | Not yet run |
| 2. Tune a draft | Passed 2026-11-30: a rule switched off with `Space`, sent to Changes with `Return`, the result announced, and its draft opened from the link. Automated: each Harness page's Settings tab reached by `Tab`; Changes reached empty and with a reviewed draft | Not yet run |
| 3. Apply and roll back | Passed 2026-11-30: reviewed, applied with the typed name, rolled back from the Hooks Safety log with the typed name, and the setting returned; focus lands on the rollback result's dismiss control. Automated: the apply review and the rollback preview reached by `Tab`; the apply, refused-rollback and completed-rollback results audited | Not yet run |
| 4. Run a suite | Passed 2026-11-30: a test scope chosen by typing, the run started with `Return`, and focus moved to the live run. Automated: populated Evals panels and a populated run page reached by `Tab` | Not yet run |
| 5. Judge a change | Passed 2026-11-30: both runs chosen from Run history, compared with `Return`, and the readings reached by `Tab`. Automated: the populated comparison audited and walked at 320 px | Not yet run |
| 6. First run | Partly: a baseline recorded and the guided first run opened by keyboard; the guide was not completed by keyboard. Automated: Baseline and its guided first run reached by `Tab` | Not yet run |

The keyboard column records a pass made in Chrome on macOS against a seeded Studio, with every
control activated from the keyboard. The automated checks it names record reach and visible focus,
not completion. A flow counts as passed only when it is completed with the keyboard alone and with
a screen reader, and the screen reader column stays open until that pass is recorded here.

## Known limits

- The checks enforce the AA target floor of 24 px. The UX specification asks for 44 px at every
  width; links and buttons have a 44 px minimum height, but no check enforces 44 px yet.
- One state is not audited: the draft-test plan, which needs a planned paired test.
- The populated states are fixtures, not engine runs; the flows, journeys, click paths and refusals
  run against the real engine in the `tests/test_e2e_studio_*.py` modules, without the
  accessibility rules.
- A button that starts work is disabled while it runs, so focus returns to the document until the
  result arrives; `Tab` resumes from the same place and the result is announced, but only a
  completed rollback moves focus to its result.
- A Harness page's Settings tab is audited as it opens; an edited row, the save bar's result and
  the draft it makes are covered by the journey tests, not by the rule set.
