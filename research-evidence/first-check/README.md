# Evidence for the first check with jsonschema-rs

These scripts compare the server with and without `services/first_check.py`. The results are for `jsonschema-rs` 0.67.0. An earlier state of the first check gave the same results with 0.68.0. Run them again before you allow a newer version.

## Set up

1. In a scratch folder, put `packages/` of commit `290b1be` into `base/` and `packages/` of the version to check into `head/`. Each copy needs a `version.py`, because the build writes that file.
2. Copy the scripts there, without the added `.txt` ending.
3. Fetch three public sources. Ours are from 30 December 2026, and their commits were not recorded.
   - `ss/` is `SchemaStore/schemastore`.
   - `suite/` is `json-schema-org/JSON-Schema-Test-Suite`.
   - `data/cfn.json` is `schema/cloudformation.schema.json` of `awslabs/goformation`.
4. Run `make_files.py` with an empty folder `files/`. `big1k.jsonl` needs the same records with a longer message.

## Compare the results

Set `PYTHONHASHSEED=0`. `diff.py` prints each case with a different result.

| Cases                             | Command, with `before` and with `after`                       | Python        | Different |
| --------------------------------- | ------------------------------------------------------------- | ------------- | --------- |
| 18,582 of the official test suite | `direct.py after suite`                                       | 3.11 and 3.15 | 0         |
| 120,000 random ones               | `direct.py after fuzz 41 30000`                               | 3.11          | 0         |
| 120,000 random ones               | `direct.py after fuzz 42 30000`                               | 3.15          | 0         |
| 120,000 random ones, `ODD=1`      | `direct.py after fuzz 52 30000`                               | 3.11          | 0         |
| 120,000 random ones, `ODD=1`      | `direct.py after fuzz 51 30000`                               | 3.15          | 0         |
| 28,951 from SchemaStore           | `public.py after public 0 2` and `public.py after public 1 2` | 3.15          | 0         |

With `ODD=1`, most schemas have an unusual `$schema` or `$id`, such as an empty one. An earlier state of the first check read an empty `$schema` differently, and seeds 41 and 42 found that.

Run them on the oldest and the newest Python. Before Python 3.14, `\B` does not match an empty text, and only a run on 3.11 shows that.

`keys.py 5 1500000` compares Python and `jsonschema-rs` on random patterns for keys. No pattern that the first check lets through finds different keys, out of 406,717 on Python 3.11. With seed 6 on Python 3.15, it is none out of 407,255. `uniq.py head` checks that the first check never takes two equal items for different ones, and times a list of 2,000 objects.

With `rust` in place of `after`, `jsonschema-rs` decides alone. That shows that the cases can find a difference: 159 of the official test suite then have another result.

## Measure the time

`bench.py 5 before=base/packages after=head/packages` starts the whole server five times for each version and prints the medians.
