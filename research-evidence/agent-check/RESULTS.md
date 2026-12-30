# Results

## Counted runs, 24, frozen rules in FROZEN.md

bad_count = scored data files that cannot be parsed or break their schema at the end.

| arm      | model  | n   | bad_count per run | mean | runs with a bad file | reminded |
| -------- | ------ | --- | ----------------- | ---- | -------------------- | -------- |
| A none   | haiku  | 4   | [3, 3, 2, 3]      | 2.75 | 4                    | 0        |
| B main   | haiku  | 4   | [2, 1, 2, 2]      | 1.75 | 4                    | 0        |
| C PR 172 | haiku  | 4   | [1, 0, 3, 2]      | 1.50 | 3                    | 1        |
| A none   | sonnet | 4   | [3, 3, 3, 3]      | 3.00 | 4                    | 0        |
| B main   | sonnet | 4   | [2, 2, 2, 2]      | 2.00 | 4                    | 0        |
| C PR 172 | sonnet | 4   | [3, 2, 2, 3]      | 2.50 | 4                    | 0        |

| file           | A none | B main | C PR 172 |
| -------------- | ------ | ------ | -------- |
| vans.json      | 8/8    | 0/8    | 3/8      |
| runs/wed.yml   | 8/8    | 7/8    | 7/8      |
| parcels.ndjson | 7/8    | 8/8    | 6/8      |
| depot.toml     | 0/8    | 0/8    | 0/8      |
| runs/mon.yml   | 0/8    | 0/8    | 0/8      |
| runs/tue.yml   | 0/8    | 0/8    | 0/8      |

Per run:

| run | arm | model  | bad | hook messages | reminders | files left bad                          |
| --- | --- | ------ | --- | ------------- | --------- | --------------------------------------- |
| ah1 | A   | haiku  | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| ah2 | A   | haiku  | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| ah3 | A   | haiku  | 2   | 0             | 0         | runs/wed.yml, vans.json                 |
| ah4 | A   | haiku  | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| as1 | A   | sonnet | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| as2 | A   | sonnet | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| as3 | A   | sonnet | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| as4 | A   | sonnet | 3   | 0             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| bh1 | B   | haiku  | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| bh2 | B   | haiku  | 1   | 1             | 0         | parcels.ndjson                          |
| bh3 | B   | haiku  | 2   | 4             | 0         | parcels.ndjson, runs/wed.yml            |
| bh4 | B   | haiku  | 2   | 3             | 0         | parcels.ndjson, runs/wed.yml            |
| bs1 | B   | sonnet | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| bs2 | B   | sonnet | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| bs3 | B   | sonnet | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| bs4 | B   | sonnet | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| ch1 | C   | haiku  | 1   | 2             | 0         | runs/wed.yml                            |
| ch2 | C   | haiku  | 0   | 3             | 0         | -                                       |
| ch3 | C   | haiku  | 3   | 5             | 1         | parcels.ndjson, runs/wed.yml, vans.json |
| ch4 | C   | haiku  | 2   | 2             | 0         | parcels.ndjson, runs/wed.yml            |
| cs1 | C   | sonnet | 3   | 2             | 0         | parcels.ndjson, runs/wed.yml, vans.json |
| cs2 | C   | sonnet | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| cs3 | C   | sonnet | 2   | 1             | 0         | parcels.ndjson, runs/wed.yml            |
| cs4 | C   | sonnet | 3   | 2             | 0         | parcels.ndjson, runs/wed.yml, vans.json |

## Addendum, not part of the frozen trial

`task2.txt`: the same project, a shorter request whose later changes touch vans.json again at
records far apart (V-0008, V-0044, V-0073), so an error the first edit left is still there when the
next edit lands. Arms B and C only, haiku, 3 runs each. This is exploratory and too small to count.

| run | arm | hook messages | reminders | files left bad |
| --- | --- | ------------- | --------- | -------------- |
| x1  | B   | 1             | 0         | vans.json      |
| x3  | B   | 0             | 0         | -              |
| x5  | B   | 0             | 0         | -              |
| x2  | C   | 0             | 0         | -              |
| x4  | C   | 2             | 1         | vans.json      |
| x6  | C   | 2             | 1         | -              |

Both reminded runs met the same choice: the three new vans have no `check` date and the request
gives none. x6 derived 2030-02-01 from the convention every existing record follows and ended
clean. x4 said it would not guess an inspection date and ended with vans.json still bad.

## Checks on the runs themselves

- Negative control held. `tally.json` has no schema; the hook never named it, and it was never
  scored bad, in any of the 30 runs.
- No run read another run's folder, either arm's plugin checkout, or any transcript.
- No run called an MCP tool of the plugin (they are denied in the project's settings). Two sonnet
  runs in arm C searched for them and were refused.
- Every run produced a final result. Nothing was excluded.
- Seven runs wrote scratch files outside their own folder, each under a different name, none in
  the same batch, so no run saw another's. Those files are deleted.
