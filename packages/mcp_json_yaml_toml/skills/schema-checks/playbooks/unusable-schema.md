# Unusable schema

Any edit was made, but nothing checked the file. The message names the schema's URL and the reason.

## 1. Fix the cause

| Reason in the message                                      | Fix                                                                                                                                                                                                                                                                            |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `the server answered HTTP 404` or `410`                    | Find the schema's current address in the tool's own documentation. Go to step 3 with it.                                                                                                                                                                                       |
| `the server took too long`, or a connection error          | The machine may be offline. Validate the file again once it is online. If the host is blocked, get a copy another way.                                                                                                                                                         |
| `is not a 'regex'` or `bad regex`                          | Python cannot read the pattern. In a copy, change each `(?<name>` to `(?P<name>` and each `\k<name>` (`\\k<name>` in JSON) to `(?P=name)`. Leave `(?<=` and `(?<!` alone.                                                                                                      |
| `Unresolvable` with a relative path                        | In a copy, change each relative `$ref` to the schema's folder URL followed by that path. If the schema is a local file, copy the linked schema into its `definitions` instead, give that copy an `$id` (`id` in Draft 4) such as `urn:part`, and set the `$ref` to `urn:part`. |
| `Unresolvable` with a full URL                             | The linked schema could not be downloaded. If its host cannot be reached, validate the file again once it can. Otherwise find its current address. In a copy of the main schema, change the `$ref` to that address.                                                            |
| `the server did not send valid JSON`, or `is not a schema` | The URL gives a web page or other data. Find the address of the raw schema.                                                                                                                                                                                                    |
| `it is not a URL, and there is no such file`               | The file names its schema by a path, which starts in the file's own folder. Correct the path, or get the schema, such as by installing the project's packages.                                                                                                                 |
| `it names a part of a schema`                              | The server can only use whole schemas. Save the part as a schema file of its own, with the definitions that it refers to, and associate that. Or tell the user that the file is not checked.                                                                                   |
| `Cannot detect format from extension`                      | Save a copy whose name ends in `.json`, `.yaml` or `.toml`.                                                                                                                                                                                                                    |
| A local file that does not exist or cannot be read         | Correct the path, or restore the file.                                                                                                                                                                                                                                         |

If no fix fits, tell the user that the file is not checked, and why.

## 2. Save the copy

Only for a fix that needs a copy. Change only what stops the schema from working, so that it still checks everything else.

- **One project:** save it in the project, such as `.schemas/global.json`. Ask before you add it to version control.
- **Several projects:** save it in a folder that they share, such as `~/.schemas/global.json`.

## 3. Use it for the file

Call `data_schema`. For a copy, `schema_url` is its absolute path as a `file://` URL.

```json
{
  "action": "associate",
  "file_path": "/home/me/app/global.json",
  "schema_url": "file:///home/me/.schemas/global.json"
}
```

The association is saved for this user on this machine, for this one file. Repeat it for each file. To undo it, use the action `disassociate`.

## 4. Check the file

`validate` the file. You are done when the schema passes the file or lists errors in it: the schema works now. Fix errors from your edit, and show the user the ones that were there before.

If the message still says that the schema could not be used, go back to step 1 with the new reason.
