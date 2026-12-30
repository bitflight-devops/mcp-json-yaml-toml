# Interrogation of the whole server

Checked at commit `25bdee0`, which is version 2.1.3 plus JSON Lines. Three adversaries reported 56 findings (20, 18 and 18). I reran every repro. Nothing was fixed in this step.

## Intent

The server helps agents with JSON, YAML, TOML and JSON Lines files:

1. It never calls a file valid when no known schema checked it, and never uses a wrong schema silently.
2. It never blames a value that is right.
3. It never changes or loses data in what it returns.
4. It never damages a user's file.
5. When it cannot check, it says so and why.

## Findings

A1, A2 and A3 are the adversaries. The scripts are not kept here. Each fix brings a test for its fault.

### Group 1: silent, or says "valid" when it is not

**1. The check after an edit is silent when the edit breaks the file.** A1, A2, A3. Breaks 5.
`01_hook_silent_when_edit_breaks_syntax.py`

```
conf/app.json  after-edit check: {}   validate: parses=False (invalid character '"' after object key:value pair)
```

Emptied files are silent too. `docs/clients.md` documents this silence, and I now think it is wrong.

**2. The check is silent after a failed fix.** A1, A2. Breaks 5.
`06_failed_fix_gets_no_second_report.py`

```
edit 1: $.port: '8080' is not of type 'integer'
edit 2 (tries a fix, port still wrong): {}
```

Documented too. A failed fix looks like a good one.

**3. A trailing comma in `package.json` counts as valid.** A1, A2. Breaks 1.
`02_trailing_comma_in_package_json_called_valid.py`

```
validate: {'parses': True, 'schema_check': 'valid'}
node:     SyntaxError: Expected double-quoted property name in JSON
```

**4. Rules are skipped if the schema's draft is written another way.** A1, A3. Breaks 1.
`r11_https_draft07_rules_skipped.py`

```
http://json-schema.org/draft-07/schema#   invalid: 'cert' is a dependency of 'tls'
https://json-schema.org/draft-07/schema#  valid
```

**5. The check misses files that a command names.** A1, A2, A3. Breaks 5.
`10_hook_misses_files_the_command_names.py`

```
mv draft.yaml conf/moved.yaml          silent
git checkout old -- conf/restored.yaml silent
sed -i ... conf/my\ app.yaml           silent
```

An edit that fixes `services[0]` and breaks `services[1]` is also missed (`13_hook_misses.py`). An edit that breaks `steps[0]` can be reported with an older error at `steps[1]` (`r16_hook_names_the_old_error.py`).

**6. A mistyped key reads as null, with success.** A1, A2, A3. Breaks 5.
`08_missing_key_reads_as_null.py`

```
database.prot (typo, no such key) -> success=True result=None
```

### Group 2: a wrong schema, or a lost choice

**7. Name patterns match wrong files and miss right ones.** A1, A3, and the research. Breaks 1.
`r07_added_catalog_ignores_folder.py`, `r13_schemastore_direct_child_not_matched.py`

```
an added pattern for a deploy folder also takes src/i18n/en.json, with "guessed": false
helmfile.d/10-apps.yaml: No schema matches this file's name
```

The research measured 99 hand-picked public repositories: 82 had files that get no schema though one fits, and 671 files in 12 repositories got a wrong one.

**8. Two running servers erase each other's saved schema choices.** A1, A2, A3. Breaks 1.
`05_association_not_shared_between_servers.py`

```
server 1 saves a, server 2 saves b. On disk: ['settings-b.yaml']
```

Every user with two sessions open is affected.

### Group 3: blames a value that is right

**9. Unquoted dates.** A1, A2, A3. Breaks 2.
`03_yaml_date_like_string_blamed.py`

```
AWSTemplateFormatVersion: 2010-09-09 -> datetime.date(2010, 9, 9) is not one of ['2010-09-09']
```

**10. CloudFormation tags such as `!Ref` and `!Equals`.** A1, A3. Breaks 2 and 3.
`r06_cloudformation_short_tags_blamed.py`

```
$.Conditions.IsProd: ['Env', 'prod'] is not of type 'object'
```

Merge, convert and queries with JSON output also drop the tags.

**11. Prices.** A1, A3. Breaks 2.
`r10_multiple_of_blames_prices.py`

```
$.book: 19.99 is not a multiple of 0.01
```

Of the 10,000 prices from 0.01 to 100.00, 1,363 are blamed.

**12. An empty YAML document after the last `---`.** A1, A3. Breaks 2.
`r09_trailing_document_marker_invalid.py`

```
Document 2: $: None is not of type 'object'
```

**13. Valid TOML and YAML that yq cannot read.** A2, A3. Breaks 2.
`11_valid_toml_and_yaml_called_unparsable.py`

```
released = 2024-05-27 07:32:00Z -> parses=False
```

**14. A JavaScript-style pattern in the schema turns the whole check off.** A3. The reply says so, but blames a schema that is right. Breaks 2.
`15_js_regex_disables_check.py`

```
^[\w-.]+$ -> not checked: Invalid schema: '^[\\w-.]+$' is not a 'regex'
```

### Group 4: changes data

**15. Whole numbers above 2^53 in JSON.** A1, A2, A3. Breaks 3.
`04_large_integers_changed_and_diff_says_identical.py`

```
in the file 1100000000000000001, returned 1100000000000000000
data_diff of two different ids: Files are identical
```

**16. Merge and convert write YAML that older readers misread.** A1, A2, A3. Breaks 3.
`r12_yaml_values_change_for_yaml11_readers.py`

```
country: no     PyYAML reads False
mode: 644       was 0644
```

**17. Merge and convert write one format into a file of another, and overwrite.** A1, A2, A3. Breaks 4.
`13_output_file_overwrites_in_another_format.py`

```
convert to toml, output_file=config.yaml -> success. config.yaml now holds TOML.
```

**18. `data_diff` calls different files identical.** A1, A2, A3. Breaks 3.
`16_diff_says_identical_for_different_structures.py`, `r17_diff_calls_different_files_identical.py`

```
two documents vs one list:                    Files are identical
ignore_order: [web, web, db] and [db, web]:   Files are identical
```

**19. An alias comes back as its name.** A2. Breaks 3.
`07_alias_returned_instead_of_value.py`

```
data services.worker -> '*defaults\n'
```

**20. An outline path with `*` returns other keys too.** A1, A2. Breaks 3.
`r14_outline_path_reads_other_keys.py`

```
.compilerOptions.paths["@/*"] -> [["./src/*"], ["./packages/lib/*"]]
```

**21. The next page of a file that changed does not fit the first page.** A2. Breaks 5.
`15_page_cursor_after_file_change.py`

### Group 5: smaller

**22. `constraint_validate` rejects expressions that the docs give.** A1, A2, A3. Breaks 2.
`14_constraint_validate_rejects_documented_expressions.py`

```
.servers[] | select(.environment == "production") | .host -> valid=False, but the query works
```

**23. A `.json` file with two values fails the check, but can be queried without a note.** A2. Breaks 5.
`17_json_file_with_two_values_is_read.py`

**24. `format` in a schema is never checked, and nothing says so.** A3. Breaks 1. This one is a decision: many schemas use `format` only as a hint.
`18_format_not_checked.py`

## Dropped

- **A1:** none.
- **A2:** one. The docs name a `YQ_DEBUG` setting and a `--help` option that the code does not have. That is true, and the docs need the fix, but it does not break the intent.
- **A3:** none.

The other 55 merge into the 24 above.
