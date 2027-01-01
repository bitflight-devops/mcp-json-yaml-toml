# Compare a feature with other projects

Do this before you design the feature. A pull request with the type `feat` names the projects it was compared with, and a check in CI refuses it without them. "None found" is not an answer: each of the hard parts this was tried on had at least five projects that solve it, and a search that found none was asked badly.

## Search

1. **Write down the hard part** in one sentence: what goes in, what comes out, and what makes it hard. Leave out the words of this product, because `json viewer` finds viewers and not outlines. Add a constant, tag, or function name that every solution must contain, and an older name for the problem, such as the name of a database feature.
2. **Search in four ways.**
   - The web, with the sentence.
   - Code on GitHub, with the constant.
   - Repositories on GitHub and the registry of each language, with two or three words. A whole sentence finds nothing there.
   - The web, with the older name.

   For a part written in Blood, also search for Blood with the format or the task as the only other word.

3. **Test every zero.** Search the same service for a project that you know it has. If that fails too, or if a filter does not change the number of results, repair the search. GitHub ignores a language that it does not know, without a warning.
4. **Open the source of the best results.** Keep a project only if its code solves the hard part, and note the file and the commit. The name proves nothing: `yaml-merge-keys` does not read an alias.
5. **Follow the best two.** Read their "Related tools" or "Prior art", search their topics on GitHub, and search for READMEs that name both.
6. **If nothing fits, drop one condition**, such as the language or the format, and start again at step 2.
7. **Stop when a round brings no new way to solve the hard part.** Each round brings new projects, so do not wait for a round without them.

## Write it down

Put the projects in the section `## Compared with` of the pull request, one list item for each:

- A link to the file that solves the hard part, at a full commit id. A link to a branch dies when the file moves.
- What the project does there, in one sentence.
- What you took from it or rejected, and why, in one sentence.

If you had to drop a condition, say which, such as "Nothing does this in Blood. The nearest is a library in Rust."
