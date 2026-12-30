# YAML tags such as `!Ref`

`!Ref`, `!Sub`, `!reference`, and `!vault` stand for a value that only the program knows. This page explains what the check does with them.

## The question

`IsProd: !Equals [!Ref Environment, prod]` is a correct AWS condition. A check that drops the tag sees a list, and says `$.Conditions.IsProd: ['Environment', 'prod'] is not of type 'object'`. On 1,151 public files with tags, the check at commit `4037832` blamed 543.

## The options

1. Drop the tag and check what is left, as before.
2. Translate an AWS tag to its long form, such as `{"Ref": "Name"}` for `!Ref Name`, and check that.
3. Let the user list the tags with a type for each, as yaml-language-server 2.0.0 does.
4. Skip the tagged value and check everything else.

## The choice

We skip a value with an unknown tag, together with everything in it, and check the rest.

- Answer "valid" when the result holds whatever the tagged value is.
- Otherwise, with no real error, answer "not checked". Give the number of skipped values and the names of the tags.
- Answer "invalid" for a real error elsewhere in the file.
- Where a skipped value is inside, use `not`, `uniqueItems`, `enum`, and `const` only if the result is the same whatever the value is.
- Report an error for `if` where both branches refuse the data, and for `contains` where no value can bring the number of matches inside its limits. For the rest they answer "not checked" when a skipped value decides them.
- `unevaluated*` counts every skipped value as one that fits, and reports the keys and items that no part of the schema checks even then. For the rest it answers "not checked". It also does so where a skipped value decides an `if`, because the other branch can check other keys.
- The prototype behind the numbers below used none of these rules where a skipped value is inside.
- The check after an edit reports only real errors.

## The evidence

| Option                               | Files blamed           |
| ------------------------------------ | ---------------------- |
| Drop the tag                         | 543 of 1,151           |
| Drop the tag, with dates fixed       | 503 of 1,151           |
| **Skip the value, with dates fixed** | **350 of 1,151**       |
| Translate to the long form           | 784 of 1,088 AWS files |

- **Skipping blames 153 fewer files.** That is 503 down to 350, with [dates](dates.md) read as text in both. The date fix alone removes the other 40 of the 543. A second reader reran 143 files and got the same verdict on all of them.
- **It finds the same mistakes elsewhere in the file.** We put 1,332 mistakes into places that both options accept. A place is one resource or one document. Each option found 750, and they never disagreed.
- **It never blamed a value because of a tag in a random test.** The second reader's 12,000 made cases gave 0 wrong blames.
- **Translation fails because the two AWS schemas do not describe the long form.** The translated values that a reader checked were right, and the schema said `type: string`.
- **A setting cannot describe `!Ref`.** One type for each tag does not fit a tag that can be a text or a number.

## The cost

Skipping cannot find a mistake at the tag itself, such as `Environment: !Ref X` where a mapping belongs. We put 239 such changes into files. Dropping the tag found 160 of them, and skipping found 0. Not all 239 are mistakes, because a tag can return a mapping in some programs. We do not know how often agents make this mistake.

For MkDocs and Ansible there is a small loss and no gain. All 22 files passed before. The second reader showed that 21 of them are valid whatever the tag stands for, so the rule can still call those 21 valid.

## The 350 files that are still blamed

They do not fit the schema, but most of them are not wrong. A reader compared 28 of them with cfn-lint 1.64.0. In 27, the linter reported nothing at the blamed place. The AWS schemas are stricter than AWS. For example, they want text for the default of a parameter, and people write a number. So a blame on such a file says that the schema does not describe it.

## The limits

- No rule was frozen before the data. A second reader reran the numbers and rejected one of them. The [index](README.md#experiments-that-we-dropped) says which.
- 364 of the 1,151 files come from the test suites of two AWS projects. Without them, 422 of 787 files were blamed before, and 271 with this rule.
- 1,088 of the 1,151 files are AWS templates. The rest are 30 authentik, 15 MkDocs, 11 GitLab, and 7 Ansible files.
- By their names, about 654 of the 1,151 files match no schema in the catalog. A user meets this rule there only after somebody chooses a schema.
- The linter is not a deployment. Nobody asked AWS to validate the files.
- `!Ref AWS::NoValue` removes a key when AWS deploys the file, so a missing required key can go unseen.

## What stays open

**Long forms without a tag.** The same AWS schemas blame `{"Ref": "Name"}` written by hand, in JSON templates too. If the check also skipped those, 280 AWS files would be blamed instead of 348. That rule would serve one vendor's schemas, and we have not decided on it.

## What would change the choice

- 20 real edits by agents to files with tags would show whether mistakes at the tag are common.
- Test three changes together on AWS files. Skip the tags, skip the long forms, and accept a number where text is wanted. If few files stay blamed, it may be better to say that these schemas do not fully describe the file.

The evidence is in [values](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/values) and [validate-values](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/validate-values).
