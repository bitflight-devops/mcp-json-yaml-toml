# What counts as right and wrong, frozen before the new code was written

Written 2026-12-30, before any line of the new check. The counts in COMPARISON.md use
only these definitions.

## The three answers a check gives

`validate` answers `valid`, `invalid`, or `not checked` for a file (or document).

## The truth

A file holds **uncertain values**: a YAML value with a tag that YAML does not define
(`!Ref`, `!reference`, `!vault`), and a date or time without quotes in TOML. Each one
has a set of **meanings**, the values a reading program may give it:

- A tagged YAML value: any JSON value. Sampled by
  `null, true, false, 0, 1, -1, 1.5, "", "x", "xxxxxxxxxxxx", [], [1], [1,1], {}, {"a":1}, {"a":"a","c":[]}`.
- A date or time without quotes in TOML: its text in the file, or a date object, which
  is no JSON type and which therefore fits no `type`, `pattern`, `enum` or `const`.
  Sampled by the text and by an object of a class of its own.

An **assignment** puts one meaning in place of each uncertain value. The truth of a file
against a schema is read from the plain `jsonschema` validator (the dialect the schema
declares, no rule of ours) over assignments:

- **always valid**: every assignment fits.
- **never valid**: no assignment fits.
- **depends**: some fit and some do not.

With one or two uncertain values the whole product of meanings is tried, so the three
are exact. With more (real files have up to hundreds of tags) the product is sampled:
every uncertain value takes the same meaning, for each meaning, plus 40 random
independent assignments. A witness found this way is proof; the absence of one is not.
So on real files "some assignment fits" and "some assignment fails" are sound, and
"no assignment fits" is only "none among those tried".

## The three faults counted

For one file and one schema, with `answer` the check's result:

1. **False blame**: `answer == invalid` and some assignment fits. The file may be
   right and we said it is wrong. This is the fault the work exists to remove.
2. **Missed real error**: no assignment fits and `answer != invalid`. The file is
   wrong whatever the values mean and we did not say so.
3. **Wrong valid**: `answer == valid` and not every assignment fits. We said the
   schema checked the file when the result depends on a value it cannot know.

A right answer is `invalid` for never valid, `valid` for always valid, and
`not checked` for depends. `not checked` for "never valid" counts as fault 2 only;
`invalid` for "depends" counts as fault 1 only.

## Known deliberate divergence

Part C of the agreed behaviour accepts a date without quotes in TOML where the schema
asks for `type: string` together with `format: date`, `date-time` or `time` that the
kind of date fits. The truth above calls that "depends", because the date-object
meaning fits no `type`. Such cases are counted apart, as `by decision`, and are not
counted as fault 3.

## What else is measured

- Lines of code of the machine for uncertain values in each arm (`wc -l` of the files
  that only exist for it, plus the added lines elsewhere).
- Wall time of one `validate` call on a large real file, and the largest file that
  still parses within yq's 30 s limit.
- One deliberate break of the new code, to show the counts can move.
