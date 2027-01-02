<!--
Title: `type(scope): what changes`. The types `feat`, `fix`, `perf`, and `revert`, and any type with `!`, go in the release.

Write for a reviewer who has the diff, and say what it does not show. Keep it under 40 lines, and remove a section that has nothing to say.

Do not wrap lines by hand. Write each paragraph and each list item as one line, however long it is.
-->

## Why

<!--
One to three short sentences: who meets the problem, what happens to them, and your approach.
The release prints this section, so write it for people who have not seen the code. For a title with `!`, also say what stops working and what to use instead.
Put a line such as `Closes #1` at the end of the description, not here.
-->

## What changed

<!-- One to three points that tell the reviewer where to look. -->

## Scope

<!-- What this covers, and what it leaves out on purpose, such as a known gap. -->

## Compared with

<!-- Only for the type `feat`, where CI asks for it. Each project that solves the hard part: a link to the file at a full commit ID, what it does there, and what you took or rejected. docs/agents/compare-projects.md says how to find them. -->

## Tradeoffs

<!-- Only the alternatives you rejected that a reviewer would ask about. -->

## Blast Radius

<!-- One or two sentences: who or what this could break, and why it is safe or risky. -->

## Verification

<!-- One to three points: what you ran, and what it showed. -->
