# Compare a feature with other projects

Do this before you design the feature. A pull request with the type `feat` names the projects it was compared with, and a check in CI refuses it without them. "None found" is not an answer: each of the hard parts this was tried on had at least five projects that solve it, and a search that found none was asked badly.

## When a search finds nothing

- **Test the search.** Search the same service for a project that you know it has. If that fails too, take words out until it is found.
- **Search for the hard part, not for the product.** `json viewer` finds viewers and not outlines. Each way to solve it has a constant, a tag, or a function name that its code must contain, such as `os.execv` or `CreateJobObject`. Search code on GitHub for each of them, and for the names that you learn from the source you open.
- **In a search for repositories, GitHub ignores a language that it does not know,** such as Blood, without a warning. Search with the name of the language as a word, and with two or three words in all. A whole sentence finds nothing there.
- **The search page of PyPI refuses scripts.** npm and crates.io have a search API.
- **Drop one condition,** such as the language or the format, and start again.

Stop when a round brings no new way to solve the hard part. Two ways differ if you would have to choose between them. Each round brings new projects, so do not wait for a round without them.

Open the source before you name a project. A name proves nothing: `yaml-merge-keys` does not read an alias.

## Write it down

Put the projects in the section `## Compared with` of the pull request, one list item for each:

- A link to the file that solves the hard part, at a full commit id. A link to a branch dies when the file moves.
- What the project does there, in one sentence.
- What you took from it or rejected, and why, in one sentence.

If you had to drop a condition, say which, such as "Nothing does this in Blood. The nearest is a library in Rust."
