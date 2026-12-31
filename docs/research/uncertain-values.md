# Two ways to check a value that only its program understands

What a YAML value with a tag such as `!Ref` means depends on the program that reads the file. The same is true for a TOML date without quotes. The pages on [dates without quotes](dates.md) and [YAML tags](yaml-tags.md) say what `validate` answers for these uncertain values.

## The question

The server could compute that answer in two ways. The second one needs less code. This page asks whether its answers are as good.

## The options

- **Three-outcome rules.** Each rule of the schema can answer "the data fits", "the data is wrong", or "it depends on the value". `anyOf`, `oneOf`, `if`, `contains`, `not`, `enum`, `const`, `uniqueItems`, `type`, and `unevaluated*` each have code for the third answer.
- **Sorted errors.** The normal validator runs once. Before that, each tagged value becomes a Python object that is no JSON value, and each date becomes its text. Only the rule `type` knows that the text was a date. The code then sorts the errors. Some hold whatever the value means, and the others depend on it.

## The choice

The server uses three-outcome rules. On real files, both ways gave the same answers. On random schemas and data, sorted errors gave many more wrong answers.

## The evidence

The scripts, the results, and the code of sorted errors are in the [evidence folder for this page](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/100e1f40254f0d38e03dc75a9db1fe98b9233d46/research-evidence/uncertain).

### What was counted

We wrote down these three faults before the code of sorted errors:

- **False blame.** The answer is `invalid`, but some meaning of the values makes the file fit the schema.
- **Missed error.** No meaning makes the file fit, but the answer is not `invalid`.
- **Wrong valid.** The answer is `valid`, but some meaning breaks the schema.

A tagged value can mean any JSON value, and we tried 16 of them. A TOML date can mean its text or a date object, which has no JSON type. For each meaning, the normal validator said whether the file fits. We did not count it as a fault if a date is accepted because it has the `format` that the schema wants. That is [a choice](dates.md#the-choice).

The tables also show the answers without either way. There, the check drops the tag and reads what is left, or reads a TOML date as a date object.

### Random schemas and data

Every way got the same pairs of a schema and data, about 1,180 with a tag and about 1,180 with a date. The schemas use Draft 3 to 2020-12.

| Uncertain value | Way                     | False blame | Missed error | Wrong valid |
| --------------- | ----------------------- | ----------- | ------------ | ----------- |
| Tag             | Drop the tag            | 195         | 0            | 346         |
| Tag             | **Three-outcome rules** | **0**       | **70**       | **0**       |
| Tag             | Sorted errors           | 0           | 194          | 381         |
| Date            | Read as a date object   | 25          | 0            | 52          |
| Date            | **Three-outcome rules** | **0**       | **16**       | **0**       |
| Date            | Sorted errors           | 42          | 125          | 15          |

### Real files with tags

We checked 263 files with their real schemas. They belong to CloudFormation, SAM, GitLab CI, MkDocs, authentik, and Ansible. For 259 of them, we could tell which answer is right:

| Way                     | False blame | Missed error | Wrong valid |
| ----------------------- | ----------- | ------------ | ----------- |
| Drop the tag            | 31          | 0            | 78          |
| **Three-outcome rules** | **0**       | **17**       | **0**       |
| Sorted errors           | 0           | 17           | 0           |

Three-outcome rules and sorted errors gave the same answer for all 263 files. Only the number of values that the message names differs.

### Why sorted errors fail

- **Tags.** Many rules apply to one type only, such as `properties`, `minLength`, and `minimum`. They skip a value without a JSON type and report nothing. The normal validator then says `valid`, although the result depends on the value. Real schemas hide this fault, because they write `type` next to such rules. Schemas that a person writes for one project often do not.
- **Dates.** Every rule but `type` sees the date as text. A `pattern` without a `type` next to it then blames a file that is right for a program that reads the date as a date.

Sorted errors would have saved about 220 lines. At the commit that we measured, they added 502 lines, and three-outcome rules added 723.

## The cost

To check a tagged value, the server first has to mark it. We loaded a YAML file of 2 MB with one tag, twice for each way:

| How tagged values are marked            | First run  | Second run |
| --------------------------------------- | ---------- | ---------- |
| Not at all                              | 9.2 s      | 11.3 s     |
| In a second pass over the file          | 16.5 s     | 17.0 s     |
| **In the pass that marks other values** | **10.4 s** | **10.6 s** |

With a file of 4 MB, the second pass went over the limit of 30 seconds for yq. The single pass did not.

Many tags cost more, because yq copies each tagged value. A later fix, for a repeated key inside a tagged value, copies it once more. With that fix, a check of a 1 MB file with many tags takes 1.1 to 1.7 times as long as before [#173](https://github.com/bitflight-devops/mcp-json-yaml-toml/pull/173), the change that added three-outcome rules. [#222](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/222) lists the slow cases and the rare faults that are left.

## The limits

- The right answer is exact only for a file with one or two uncertain values. For a file with more, we did not try every combination of meanings.
- The real files have tags. We did not test real TOML files with dates.
- The real files come from the same collection as those on the page about [YAML tags](yaml-tags.md), so they were not new to us.
- No second reader reran these numbers.

## What would change the choice

Sorted errors would be good enough with a validator that tells "this rule does not apply to the value" apart from "the value fits this rule".
