# Privacy policy

The server reads and checks your files on your own computer. It sends no file contents and no usage data to anyone. It has no account and no API key.

## What the server downloads

The server makes these requests. Each one tells the other side your IP address and which file you want.

| What                                          | From where                                                                                                                                                                                     | When                                                                                                                                                                                                                                                                                                              |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The yq program                                | [GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-privacy-statement), from the releases of [mikefarah/yq](https://github.com/mikefarah/yq/releases)                      | When it first needs yq and the computer has no version that fits. [The yq page](docs/yq-wrapper.md) has the rules.                                                                                                                                                                                                |
| The list of schemas of SchemaStore.org        | [SchemaStore.org](https://www.schemastore.org)                                                                                                                                                 | When a tool looks for the schema of a file that has no explicit one, and when `find` lists or searches schemas, or `associate` gets the name of a schema.                                                                                                                                                         |
| A catalog that you add with a web address     | That address                                                                                                                                                                                   | When you add it, and when a tool looks for a schema.                                                                                                                                                                                                                                                              |
| A catalog or schema in another Git repository | The Git address that a catalog or side file of your project, of a folder above it, or of your home folder, your file, or the call names. A catalog or side file there can name more addresses. | When a tool needs it for a file, or checks the side file that names it. A search with `find`, a list for a folder, and `associate` with a name ask all repositories that those side files bring in, also those for other files. Your Git program makes the request, and uses the login that it has for that host. |
| A schema, and the schemas it links to         | The address that your file, your catalog, the call, or SchemaStore.org names, on any host                                                                                                      | When a tool needs it.                                                                                                                                                                                                                                                                                             |

The server keeps a copy of each catalog and schema, and downloads it again if it needs one that is more than 24 hours old. For a Git repository, that time is one hour, and a full commit ID needs no new download. If the download fails, the server uses the saved copy. It does not delete a copy because of its age.

If you run `mcp-json-yaml-toml refresh`, or an agent uses the action `refresh`, the server asks at once for each copy that it saved with its address, for all projects on this computer. A full commit ID needs no request then either. To end the requests for an address from the web, delete the copy and the `.url` file beside it. For a tag or branch of a Git repository, delete the one file that [the output names](docs/schema-choice.md#get-new-versions-now) if the address cannot be fetched. Other files in the folder of that file hold the address of the repository too. A check that needs the address later saves it again.

The check after each edit makes these requests too. Once the server runs, a check downloads nothing if all of these are true:

- The computer has a version of yq that fits.
- The file is not a project's side file that names other Git repositories. Each check of it looks for them.
- The file itself, a user schema association, or a project schema association names the schema by a path or a `file://` URL. If more than one of them does, [the first in the order](docs/schema-choice.md#the-order) counts.
- That schema links to no `http` or `https` address. A relative link can lead to one too. It does if the `$id` of the schema, or of the part that holds the link, is an `http` or `https` address.

If `GITHUB_TOKEN` or `GH_TOKEN` is set, the server sends the token to GitHub when it downloads yq.

If a host refuses a request for a schema or a catalog, and your [`.netrc`](docs/schema-choice.md#schemas-that-need-a-login) has a login for that host, the server sends the login to that host, and only over `https`. The server does not save the login.

## What uv downloads

The plugins and the setup in the README start the server with `uvx`, a command of [uv](https://docs.astral.sh/uv/). In Pi and OMP, the check after each edit has a server of its own. It starts with the session, even if you edit no file.

uv makes these requests:

- It downloads the server and the Python packages that the server needs from [PyPI](https://pypi.org).
- At later starts, it can ask PyPI about these packages again. With `mcp-json-yaml-toml@latest`, it does so at each start.
- If it finds no Python that fits, it downloads one from Astral, the company behind uv, or from GitHub.

## What the server keeps

The server writes to your home folder: the yq program, copies of schemas and catalogs, the schema associations that you save, and a log. The copies and the associations are in `~/.cache/mcp-json-yaml-toml/schemas`. Beside each copy from the web is a `.url` file with the address that it came from. If that address holds a login or a token, the `.url` file holds it too. On Linux and macOS, only your user account can read the `.url` files. The settings in `schema_config.json` hold the addresses of the catalogs that you added and of the schemas that you associated, also with a login or a token. Other accounts on the computer may be able to read the settings. Of a commit in another Git repository, the server keeps the names and email addresses of the author and the committer, the message, the names of all files, and the contents of the files that it needed. If the Git server [cannot leave out files](docs/schema-choice.md#versions), the contents of all files in that commit are kept too. [Environment variables](docs/environment-variables.md#logging) says where the log is. The log stays on your computer.

## Check it yourself

The [source code](https://github.com/bitflight-devops/mcp-json-yaml-toml) is open.
