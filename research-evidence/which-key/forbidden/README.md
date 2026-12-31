# Does the server name a forbidden key?

A schema can forbid a key with `false`. These scripts check whether the message about `anyOf` or `oneOf` names that key. The last column of the table is for the commit 230ca2492c403d7b16100a9337a006917906136d.

| Script                     | Question                                                               | Version 3.6.0    | Now              |
| -------------------------- | ---------------------------------------------------------------------- | ---------------- | ---------------- |
| `forbid.py.txt`            | How many of 3,039 forbidden keys does a message name alone?            | 2,683            | 3,019            |
| `random_forms.py.txt`      | How many of 4,500 known mistakes in random schemas does it name alone? | 2,371            | 2,793            |
| `order.py.txt`             | Does the order of the forms change which place is named?               | No case seen     | No case in 1,738 |
| `conditional_false.py.txt` | Which schemas of SchemaStore use `false` in `then` or `else`?          | `uxp-manifest-5` | `uxp-manifest-5` |

- Run `random_forms.py.txt` with the seeds 1, 2, and 3, and 1,500 schemas each.
- `random_order.py.txt` is the same with shared definitions and forms that can be null. It also turns the order of the outer forms.
- `order.py.txt` stops after a given time, so its number of messages changes from run to run. We read the messages that differ. They list the same places in another order.
- The scripts read a copy of SchemaStore and helper scripts from the folder of the session that wrote them. Change the paths before you run them.
