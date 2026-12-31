<!--
Title: `type(scope): what changes`. The types `feat`, `fix`, `perf`, and `revert`, and any type with `!`, go in the release.

The sections from Why to Verification are for a reviewer who has the diff, and take one minute to read, so keep them under 40 lines. Say what the diff does not show. Remove a section that has nothing to say.
-->

## Why

<!-- Who meets the problem, what happens to them, and what it costs to leave it. Then your approach, in a sentence. -->

## What changed

<!-- One to three points that tell the reviewer where to look. -->

## Scope

<!-- What this covers, and what it leaves out on purpose, such as a known gap. -->

## Tradeoffs

<!-- Only the alternatives you rejected that a reviewer would ask about. -->

## Blast Radius

<!-- One or two sentences: who or what this could break, and why it is safe or risky. -->

## Verification

<!-- One to three points: what you ran, and what it showed. -->

## Release note

<!--
The release prints this block for people who use the server and have not seen the code.
Say who meets the problem and what they see, with the exact error if there is one. Then say what happens now.
Leave it empty when the title does not go in the release.
-->

<!-- prettier-ignore -->
````release-note

````

## How to upgrade

<!--
Only for a title with `!`. Say what stops working and for whom, and give the exact setting, call, or command to use instead.
-->

<!-- prettier-ignore -->
````upgrade-steps

````
