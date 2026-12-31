# Convert and merge files

[`data_query`](tools.md#data_query) returns a file in another format, or two files as one. It does not write a file. A result of more than 10,000 characters comes in [pages](tools.md#pages), so join them before you save the text.

## Convert a file

1. Call `data_query` with the expression `.` and an `output_format`:

   ```json
   {
     "file_path": "pyproject.toml",
     "expression": ".",
     "output_format": "yaml"
   }
   ```

2. Read what this table says about your two formats, and check those places in the result. The table lists the changes that we know, so compare the result with the file before you replace it.

| From                                 | To                   | What happens                                                                                                                                                                                                                                                                  |
| ------------------------------------ | -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Any                                  | Another format       | Comments can be lost, or end up at another key, where they seem to describe something else. JSON output has none.                                                                                                                                                             |
| YAML                                 | JSON or TOML         | Tags such as `!Ref` are dropped, and aliases become their values.                                                                                                                                                                                                             |
| YAML or TOML                         | JSON                 | Dates become text. Infinity and NaN give an error, and in YAML `0b11` can give one. In YAML, a whole number above 2^63 gives an error or loses digits. In TOML, one of more than 64 bits gives an error.                                                                      |
| YAML                                 | JSON                 | JSON drops all but the last value of a repeated key. A list or mapping that is a key becomes `""`, so only the last one in each mapping stays. The `advisory` tells you the place of one such key. If a document has both kinds, it tells you only about the list or mapping. |
| YAML                                 | `props`              | All but the last value of a repeated key are lost, and so is a value whose key is a list or mapping. No `advisory` tells you.                                                                                                                                                 |
| YAML                                 | JSON Lines (`jsonl`) | A repeated key stays twice, and most JSON readers keep only the last value. Each list or mapping that is a key becomes `""`. No `advisory` tells you.                                                                                                                         |
| YAML                                 | Any                  | An alias gives an error if its document has no such anchor, if it contains itself, or if it multiplies to millions of values.                                                                                                                                                 |
| JSON or JSON Lines                   | JSON                 | `1.0` becomes `1`.                                                                                                                                                                                                                                                            |
| JSON or JSON Lines                   | YAML                 | `1.0` becomes `1`, and whole numbers above 2^53 are rounded. The `advisory` names the first one.                                                                                                                                                                              |
| JSON or TOML                         | YAML                 | Text such as `NO`, `on`, and `10:30` has no quotes. YAML 1.1 readers, such as PyYAML, read it as another type.                                                                                                                                                                |
| TOML                                 | YAML                 | All comments are lost. Whole numbers are written in decimal, so `0xFF` becomes `255`. A whole number of more than 64 bits gives an error.                                                                                                                                     |
| Any                                  | TOML                 | A null in a table, a list at the top level, and a whole number of more than 64 bits give an error, because TOML cannot hold them. A single value, such as `42` or `null`, comes back as text.                                                                                 |
| Several YAML documents or JSON lines | JSON                 | They become one list. TOML output gives an error. For one YAML document, use `document_index`.                                                                                                                                                                                |

The server looks for both kinds of key only in a file of up to 100,000 bytes, because the search reads the whole file again. In a larger file, no `advisory` tells you about them. It looks for faulty aliases only in a file of up to 1 MB.

## Merge two files

yq's `load` reads the second file, and `*c` merges it into the first one. Values of the second file win. Its lists replace those of the first file.

1. Call `data_query` with this expression, and with your own path of the second file:

   ```json
   {
     "file_path": "base.yaml",
     "expression": "explode(.) *c (load(\"/path/to/override.yaml\") | explode(.) | (.. | select(kind != \"scalar\")) style=\"\")"
   }
   ```

   - Use the absolute path, because a relative one starts in the working directory of the server.
   - The second file can be YAML or JSON, but not TOML. If it is TOML, [convert it](#convert-a-file) to YAML first. A time without a date, such as `03:04:05`, then becomes text. `inf` and `nan` become text too, unless you write them as `.inf` and `.nan` in the YAML file before the merge.
   - The second file cannot be JSON with comments. `load` can put the text of a comment into a key or a value, without an error. Make a copy without the comments first.
   - `load` refuses JSON that writes an emoji as `\ud83d\ude00`.
   - If the first file has several YAML documents, add a `document_index`. The result is then that document alone, so replace only that document in the file. Without a `document_index`, the expression runs on every document. On a JSON Lines file, it always runs on every line.

2. Compare the comments of the result with those of the first file. Some can be lost or end up at another key, and JSON output has none. The result has values in place of aliases.

3. If the first file has tags, such as `!Ref`, compare the tags with this table. No operator is right for the tags of both files:

   | In the first file                                 | `*c`                                                                              | `*`                                                                                                            |
   | ------------------------------------------------- | --------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
   | A mapping that the second file only adds a key to | It loses its tag. `!Policy {x: 1}` becomes `!!map`.                               | It keeps `!Policy`, and hides a tag that the second file gives the mapping.                                    |
   | A tagged value that the second file replaces      | It takes the tag of the second file, or `!!str` or `!!int` if that file has none. | It keeps the old tag. `!Ref my-bucket` and `other-bucket` give `!Ref other-bucket`, which is another resource. |

   If the first file tags mappings that the second one only adds keys to, use `*` in place of `*c`. Then check every value that the second file replaces.

The shorter `. * load("...")` can lose data, or give YAML that cannot be read. That happens if the second file is JSON, or sets a value that has an anchor.

### Merge two JSON files

JSON output changes numbers in the whole result. `1.0` becomes `1`, `2.50` becomes `2.5`, and whole numbers above 2^53 can be rounded. The `advisory` then names the first one, but only for numbers of the first file. If that matters, use jq 1.7 or newer:

```bash
jq -s '.[0] * .[1]' base.json override.json
```
