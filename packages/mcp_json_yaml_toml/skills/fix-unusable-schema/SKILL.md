---
name: fix-unusable-schema
description: Give a file a working schema when data or data_schema says "The schema for this file could not be used".
---

# Fix a schema that cannot be used

The edit was made, but nothing checked it. The message names the schema's URL and the reason.

## 1. Fix the cause

| Reason in the message                                        | Fix                                                                                                                          |
| ------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| `the server answered HTTP 301`, `302`, `303`, `307` or `308` | The schema moved. Find the final URL and go to step 3 with it. No copy is needed.                                            |
| `the server answered HTTP 404`                               | Find the schema's current address in the tool's own documentation. Go to step 3 with it.                                     |
| `the server took too long`, or a connection error            | The machine may be offline. Validate the file again once it is online. If the host is blocked, get a copy another way.       |
| `is not a 'regex'` or `bad regex`                            | Python cannot read the pattern. In a copy, change each named group `(?<name>` to `(?P<name>`. Leave `(?<=` and `(?<!` alone. |
| `Unresolvable` with a relative path                          | The link needs a full address. In a copy, change each relative `$ref` to the schema's folder URL followed by that path.      |
| `Unresolvable` with a full URL                               | The linked schema could not be downloaded. Open that URL, then treat it as one of the rows above.                            |
| `the server did not send valid JSON`, or `is not a schema`   | The URL gives a web page or other data. Find the address of the raw schema.                                                  |
| `missing an 'http://' or 'https://' protocol`                | The file names its schema by a path. Go to step 3 with the `file://` URL of that schema.                                     |
| `Cannot detect format from extension`                        | Save a copy whose name ends in `.json`, `.yaml` or `.toml`.                                                                  |
| A local file that does not exist or cannot be read           | Correct the path, or restore the file.                                                                                       |

If no fix fits, tell the user that the file is not checked, and why.

## 2. Save the copy

Skip this step if you have a URL that works.

- **One project:** save it in the project, such as `.schemas/global.json`. Ask before you add it to version control.
- **Several projects:** save it in a folder that they share, such as `~/.schemas/global.json`.

Change only what stops the schema from working, so that it still checks everything else.

## 3. Use it for the file

Call `data_schema`. For a copy, `schema_url` is its absolute path as a `file://` URL.

```json
{
  "action": "associate",
  "file_path": "global.json",
  "schema_url": "file:///home/me/.schemas/global.json"
}
```

The association is saved for this user on this machine, for this one file. Repeat it for each file. To undo it, use the action `disassociate`.

## 4. Check the file

Call `data_schema` with the action `validate`. You are done when `schema_message` is one of these:

- `Schema validation passed`.
- `Schema validation failed`, with errors in the file. The schema works now. Fix the errors, or show them to the user if they were there before your edit.

If it still says that the schema could not be used, go back to step 1 with the new reason.
