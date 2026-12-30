# Evidence for the first check with jsonschema-rs

These scripts compare the server with and without `services/first_check.py`. All of them ran against `jsonschema-rs` 0.68.0. With 0.67.0, all ran except the random cases with seeds 23 and 24. Run them again before you allow a newer version.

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

| Cases                             | Command, with `before` and with `after`                       | Different |
| --------------------------------- | ------------------------------------------------------------- | --------- |
| 18,582 of the official test suite | `direct.py after suite`                                       | 0         |
| 4 × 60,000 random ones            | `direct.py after fuzz 21 15000`, also with seeds 22, 23, 24   | 0         |
| 60,000 random ones, later         | `direct.py after fuzz 777 15000`                              | 0         |
| 28,951 from SchemaStore           | `public.py after public 0 2` and `public.py after public 1 2` | 0         |

With `rust` in place of `after`, `jsonschema-rs` decides alone. That shows that the cases can find a difference: 169 of the official test suite then have another result.

## Measure the time

`bench.py 5 before=base/packages after=head/packages` starts the whole server five times for each version and prints the medians.
