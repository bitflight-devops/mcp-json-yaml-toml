# Goals

Version 1, 31 December 2026

**Purpose**: People can let AI agents work on their JSON, JSON Lines, YAML, and TOML data, and rely on the result.

Each goal names a result, so it holds however this project is built.

1. **Broken data is noticed before anyone relies on it.** When a change leaves data that cannot be read or does not fit its schema, someone who can fix it finds out, without having to ask.
   - Not met if, in a project with the checks set up, broken data reaches others and nobody was told.
2. **Nobody is misled about their data.** What this project says about it is true, and never sounds more certain than it is.
   - Not met if this project calls data valid, or states something as a fact, without having established it.
3. **Agents understand the data before they change it.** They know what it holds and how it is laid out, even when it is too large to read in full.
   - Not met if agents do just as well on large data without this project.
4. **Everyone who works on the same data gets the same answer about it.** That holds for any person, agent, or computer.
   - Not met if two people with the same files get different answers, and neither is told why.

## Check a change against the goals

Every review of a pull request does this check and reports the result:

1. For each goal, say whether the change serves it, does not affect it, or works against it. Give the evidence, such as a run, a test, or the lines of code.
2. Report a change that works against a goal as a finding that blocks the merge, also if all tests pass.
3. If the change adds a tool, a check, or an option, look for a comparison that shows that agents do better with it than without it. Report it if there is none.

The check is complete when the review has a result for each of the four goals.

## Change the goals

Only the maintainer decides what the goals mean. A pull request that changes a goal raises the version above, and says what changed and that the maintainer decided it.
