# Two ways to check a file that holds a value only its program understands

A date without quotes in TOML and a YAML value with a tag such as `!Ref` are values
that only the reading program settles. [dates](dates.md) and [yaml-tags](yaml-tags.md)
say what `validate` answers for them. This page compares the two ways of computing that
answer, because the second one is much the smaller and the question is whether it is
also true.

## The two ways

**Three outcomes in the rules.** Every rule of the schema is replaced by one that can
answer "the data fits", "the data is wrong", or "it depends on the value". `anyOf`,
`oneOf`, `if`, `contains`, `not`, `enum`, `const`, `uniqueItems`, `type` and
`unevaluated*` each say how they combine a result that depends. This is what the server
does.

**One run and a walk of the errors.** The plain validator runs over data in which a
tagged value is an object of no JSON type and a date is the text in the file, with
`type` the one rule that knows a date. Each error it reports is then sorted into one
that holds whatever the values mean and one that depends on them.

## What was counted

For a file and a schema, with the answer `invalid`, `not checked` or `valid`:

- **False blame**: `invalid`, and some meaning of the values fits the schema.
- **Missed real error**: no meaning fits, and the answer is not `invalid`.
- **Wrong valid**: `valid`, and some meaning does not fit.

The meanings of a tagged value are every JSON value, sampled by 16 of them; of a TOML
date, its text and a date object, which is of no JSON type. The truth is read from the
plain validator over those meanings, and is exact where one or two values are uncertain.

## The numbers

Random schema and data pairs, about 1,180 of each kind, the same pairs for every way,
drafts 3 to 2020-12:

| Way             | Kind | False blame | Missed real error | Wrong valid |
| --------------- | ---- | ----------- | ----------------- | ----------- |
| Drop the tag    | tag  | 195         | 0                 | 346         |
| Three outcomes  | tag  | **0**       | **70**            | **0**       |
| One run, a walk | tag  | 0           | 194               | 381         |
| Date as a date  | date | 25          | 0                 | 52          |
| Three outcomes  | date | **0**       | **16**            | **0**       |
| One run, a walk | date | 42          | 125               | 15          |

263 real files with tags and their real schemas (CloudFormation, SAM, GitLab CI,
mkdocs, authentik, Ansible), 259 of which have a truth:

| Way             | False blame | Missed real error | Wrong valid |
| --------------- | ----------- | ----------------- | ----------- |
| Drop the tag    | 31          | 0                 | 78          |
| Three outcomes  | **0**       | **17**            | **0**       |
| One run, a walk | 0           | 17                | 0           |

The two ways answered the same for every one of the 263 files. They differ only in how
many values the message names.

## What the numbers mean

On real schemas the smaller way is as good, and at the commit that measured it, it was
about 220 lines shorter (502 added lines against 723). On made-up pairs it is much worse, for one reason that no
amount of care removes: a value of no JSON type is **skipped in silence** by every rule
that applies to one type only, such as `properties`, `minLength` or `minimum`. The
plain validator cannot tell "nothing to check here" from "a rule said nothing because
the value has no type", so it answers `valid` where the result depends. Real schemas
hide this because they write `type` next to those rules; a hand-written schema often
does not.

A date without quotes is text for every rule, so a rule that constrains text without a
`type` next to it, such as a bare `pattern`, blames a file that a program reading TOML
dates would accept.

So the server keeps the three outcomes in the rules. The evidence for the choice, and
the prototype of the other way, were measured at the commit that added this page.

## What was measured about the cost

Loading one YAML file of 2 MB with a single tag, two runs each: 9.2 s and 11.3 s
without the marking of tagged values, 16.5 s and 17.0 s when it took two walks of the
file, and 10.4 s and 10.6 s when it takes one. At 4 MB the two walks passed yq's limit
of 30 seconds and the one walk did not.

Many tags cost more, because yq copies each tagged value. The later fix for a repeated key
inside a tagged value adds another copy. With that fix, a check of a file of 1 MB with many
tags takes 1.1 to 1.7 times as long as before this change.
