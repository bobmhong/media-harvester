# Media Harvester CLI reference

[Home](../README.md) · [User guide](user-guide.md) · [Architecture](architecture.md) · [Technical design](technical-design.md)

## Command summary

```text
media-harvester [--db PATH] probe (PATH | --icloud) [--limit N]
media-harvester [--db PATH] scan (PATH | --icloud) [--name NAME] [--verify] [--no-count]
media-harvester [--db PATH] status [--source NAME] [--watch [SECONDS]] [--total N] [--json]
media-harvester [--db PATH] logs [--source NAME] [--limit N] [--errors]
media-harvester [--db PATH] stats
media-harvester [--db PATH] list [VIEW] [--source NAME] [--kind KIND] [--search TEXT]
                              [--limit N] [--offset N] [--jsonl]
media-harvester [--db PATH] tag PREFIX LABEL [--remove]
media-harvester [--db PATH] serve [--port PORT] [--no-open]
```

Use `--help` at the top level or after any command. From a checkout, `python -m media_harvester` accepts the same arguments. Python 3.10 or newer is required. Basic folder inventory works with the standard library alone.

### Catalog selection

Put `--db` **before** the command. The CLI chooses the first applicable value.

1. `--db PATH` on the current invocation.
2. `MEDIA_HARVESTER_DB` in the environment.
3. `~/.media-harvester/catalog.sqlite3` under the current user's home directory.

Only `scan` creates a database. Keep it outside all scanned directories. Use an absolute path if you run commands from several working directories.

```bash
media-harvester --db "$HOME/catalogs/family.sqlite3" scan "/path/to/export" --name Family
media-harvester --db "$HOME/catalogs/family.sqlite3" stats
```

## Probe

`probe` takes one folder path or `--icloud`. The latter selects the Windows iCloud Photos folder, including through WSL. `--limit` defaults to 10 and must be positive. It counts file entries before extension filtering. The command reads directory metadata only, creates no database and prints a JSON object.

| Property | Meaning |
| --- | --- |
| `root` | Resolved directory |
| `entries` | Number of sampled files |
| `local_media` | Recognized extensions without a detected placeholder flag |
| `placeholders` | Recognized extensions with a detected placeholder flag |
| `other` | Sampled files with other extensions |

Use `scan` on a Mac Photos package to read Photos metadata. `probe` uses ordinary folder traversal even when passed the package path.

## Scan

`scan` takes one directory, one Mac Photos package or `--icloud`. `--name` defaults to the directory's final path component, or `iCloud` for automatic discovery. The catalog binds the name to its resolved path. `--verify` forces hashing and metadata inspection of available files, including unchanged ones.

Folder scans count recognized media entries before processing them. Use `--no-count` to skip the extra directory traversal. Mac Photos uses its record count when available.

The JSON summary identifies `source` and `type`. Counts describe the current run. The nested `metrics` object holds the final status snapshot.

| Property | Meaning |
| --- | --- |
| `hashed` | Files read and hashed, including files whose bytes match an existing asset |
| `reused` | Files with a matching cached fingerprint |
| `missing` | Previously present locations marked missing during final reconciliation |
| `errors` | Recoverable errors reported during this run |
| `skipped` | Folder entries reaching the extension check with an unsupported extension. Entries excluded during traversal are outside this count. |
| `placeholders` | Sync placeholders cataloged by a folder scan |
| `photos` | Mac Photos records visited, including records with errors |
| `cloud_only`, `referenced`, `unavailable` | Mac Photos records classified into each respective state |

One Photos record can supply several files. These counters have different units and should not be added to obtain a library size. An interrupted or fatal run may end without a summary. Rerun the same command to resume through fingerprint reuse.

## Status and logs

`status` reports the newest registered scan, optionally for one source. It reads the SQLite scan record and the latest matching event. For earlier versions or expired logs, the fallback reports saved counts and logical file sizes. Missing timing data stays unknown. Cataloged bytes can include reused files.

| Option | Behavior |
| --- | --- |
| `--source NAME` | Restrict either command to the named source. |
| `status --watch [SECONDS]` | Repeat while the selected scan runs, every five seconds by default. Stop when the scan ends. |
| `status --json` | Emit one JSON object per update for scripts. |
| `status --total N` | Supply a positive estimated total for the monitor, useful after `scan --no-count`. The scan itself is unchanged. |
| `logs --limit N` | Show the latest N matching events, oldest first, as JSON Lines. The default is 20. |
| `logs --errors` | Limit results to file errors, fatal failures and metadata warnings. Warnings alone do not cause a partial scan. |

```bash
media-harvester status --watch 10 --json
media-harvester status --source Amazon --total 12000
media-harvester logs --errors --limit 10
```

The default log is `~/.media-harvester/catalog.sqlite3.scan.log`. Custom catalogs use their resolved database pathname with `.scan.log` appended. The scanner rotates at 5 MiB and retains three older files. Both commands use this same path. Events can contain sensitive paths and filenames. Preflight failures before the scanner acquires its lock appear only in the terminal.

| Snapshot property | Interpretation |
| --- | --- |
| `scan_id`, `source`, `started`, `time` | Catalog run ID, name, UTC start and UTC event timestamp |
| `state` | `running`, `complete`, `partial` (finished with errors), `interrupted`, `failed`, or `incomplete` (no finish and no active scan lock) |
| `processed`, `committed`, `total` | Items attempted, items through the last committed batch, and estimated total. Includes placeholders and attempted items with errors. A Mac Photos record counts once even if it has several files. |
| `items_per_minute`, `eta_seconds` | Recent item rate and estimated seconds remaining. The ETA is null until a rate and a larger total are available. |
| `bytes_hashed`, `bytes_per_second` | Data fed to SHA-256, including an in-progress file, and average bytes hashed per elapsed second. Excludes reused files, placeholders and decoder reads. |
| `stage`, `current_file` | Active operation and sampled filename, when available |
| `elapsed_seconds`, `stage_seconds` | Wall time and cumulative seconds by stage |
| `counts` | Scan counters at the time of the event |

## Stats

`stats` prints one JSON object. Counts include the latest retained observations from offline sources.

| Property | Meaning |
| --- | --- |
| `assets` | Unique hashes with at least one present location |
| `files` | Present locations across those hashes |
| `duplicates` | Hashes with more than one present location |
| `single` | Hashes with locations in only one distinct source |
| `bytes` | Sum of sizes counted once per current hash |
| `repeat_bytes` | Sum of `(copies - 1) × size` across current hashes |
| `remote` | Folder placeholders plus cloud-only Mac Photos records |
| `sources` | Source names, roots, types, local and remote counts, connectivity, last successful scan and latest scan status |

For example, three paths containing identical 2 MiB files in one folder contribute one asset, three files, one duplicate group, one single-source asset and 4 MiB of repeated logical bytes. Hard links, intentional backups and filesystem storage policies make this an unreliable estimate of recoverable space.

## List

`list` defaults to `all`. With no limit it emits every matching record. Text mode shows a 12-character digest prefix for local assets. Use `--jsonl` for full details.

| View | Browser label | Record returned |
| --- | --- | --- |
| `all` | All assets | Current asset |
| `duplicates` | Exact copies | Asset with two or more present paths |
| `single` | One source | Asset in one distinct source |
| `similar` | Possible matches | Pair of different local assets sharing a normalized name or visual signature within the matching thresholds |
| `cloud-matches` | Cloud matches | Remote record paired with a local asset by name and kind |
| `remote` | Cloud only | Placeholder or cloud-only Photos record |
| `inventory` | Sync inventory | Any Mac Photos record or synced folder placeholder |
| `missing` | Missing | Asset with no present location |

| Option | Behavior |
| --- | --- |
| `--source NAME` | Select an exact source name. An asset result still includes its other locations. A pair may match either side. |
| `--kind KIND` | Choose `image`, `video` or `audio`. |
| `--search TEXT` | Substring search. Asset views examine paths, names, labels, digests, capture dates, tags and linked Photos metadata. Inventory searches names, metadata and record keys. Cloud matches search the remote name and metadata plus the local path. |
| `--limit N` | Maximum returned records. Default `-1` means all records. Zero returns none. |
| `--offset N` | Skip this many results, starting at zero. Use a nonnegative integer. |
| `--jsonl` | Emit one JSON object per line. Each pair is one record. |

```bash
media-harvester list duplicates --source Amazon
media-harvester list single --kind video
media-harvester list similar --kind image --limit 25
media-harvester list cloud-matches --offset 25 --limit 25
media-harvester list --search screen-capture
```

### Export records

Redirect standard output to a new file outside the scanned sources. Bash `>` overwrites an existing file. Treat exports as private data because they can include absolute paths, timestamps, albums and tags.

```bash
media-harvester list all --jsonl > assets.jsonl
media-harvester list remote --jsonl > remote.jsonl
media-harvester list cloud-matches --jsonl > candidates.jsonl
```

| Record shape | Key fields |
| --- | --- |
| Asset | `id`, full `sha256`, `size` in bytes, `kind`, optional media metadata, `first_seen`, `tags`, `copies`, `source_count` and `locations` |
| Location inside an asset | `source`, `root`, relative `path`, display `filename`, integer `present`, `mtime_ns`, scan start `observed`, `labels` and linked `photos` |
| Inventory record | `source`, `uuid`, `filename`, `kind`, `status` and `metadata`. For placeholders the UUID field holds the relative path. |
| Match pair | `left`, `right` and a list of `reasons`. For cloud matches the left side is the inventory record. |

A location with `present=0` is historical. Use `copies` for current path counts. Use full hashes to compare local assets across exports. Keep source and UUID together for inventory records. An export contains metadata only and cannot restore original media or rebuild the complete scan history.

## Tag

`tag PREFIX LABEL` assigns a manual tag to one content identity. Use a unique SHA-256 prefix of at least eight hex characters. Quote labels containing spaces. Append `--remove` to remove the exact manual label. Reapplying a label is safe. The command prints the resulting asset.

```bash
media-harvester tag HASH_PREFIX "family archive"
media-harvester list --search "family archive"
media-harvester tag HASH_PREFIX "family archive" --remove
```

Substitute a real digest prefix for `HASH_PREFIX`. Remote records have no content digest to tag.

## Serve

`serve` presents a read-only browser at [127.0.0.1 on port 8765](http://127.0.0.1:8765/). Use `--no-open` to suppress automatic browser launch and `--port PORT` to choose a different port. The command prints the URL. Stop it with Ctrl+C.

## Scripting and exit codes

Summaries, listings and the server URL go to standard output. Progress, warnings and handled errors go to standard error.

| Code | Meaning |
| --- | --- |
| 0 | Command succeeded. An empty listing is also a success. |
| 1 | Handled runtime failure or a completed scan with recoverable errors |
| 2 | Invalid command syntax or argument choice |
| 130 | Keyboard interruption, including stopping the server with Ctrl+C |

Check the exit code before treating a scan as complete. Check `sources[].finished`, `sources[].errors` and `sources[].last_complete` in `stats` when reviewing a prior run.
