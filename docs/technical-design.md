# Technical design

[Home](../README.md) · [Architecture](architecture.md) · [User guide](user-guide.md) · [CLI reference](cli-reference.md)

This document describes Media Harvester 0.1.0 and SQLite schema version 1. The executable schema lives in [catalog.py](../media_harvester/catalog.py). The [architecture](architecture.md) explains the component boundaries and product decisions.

## Data model

```mermaid
erDiagram
    sources ||--o{ scans : records
    sources ||--o{ locations : contains
    scans ||--o{ locations : observes
    assets ||--o{ locations : occupies
    assets ||--o{ tags : carries
    sources ||--o{ photos : supplies
    scans ||--o{ photos : observes
    photos ||--o{ photo_files : links
```

| Table | Key and stored data | Invariant |
| --- | --- | --- |
| `sources` | Integer `id`, name, absolute root, type, last complete timestamp | Name and root are independently unique. Types are `folder` and `photos`. |
| `scans` | Integer `id`, source, start, optional finish and error count | A null finish denotes an active or interrupted run. The greatest scan ID per source drives status. |
| `assets` | Integer `id`, unique SHA-256, byte size, kind, first seen, optional media features | Content identity survives renames and changes to the set of paths. |
| `locations` | Composite key `(source_id, path, asset_id)` plus display filename, normalized stem, labels, fingerprint, scan ID and presence flag | A partial unique index on `(source_id, path)` permits only one present asset per path. |
| `photos` | Composite key `(source_id, uuid)` plus filename, stem, kind, status, JSON metadata and scan ID | A Mac record uses the Photos UUID. A folder placeholder uses its relative path as `uuid`. |
| `photo_files` | Composite key `(source_id, uuid, role)` plus relative path | The parent photo owns these links through a cascading foreign key. Roles are `original`, `live` and `raw`. |
| `tags` | Composite key `(asset_id, tag, origin)` | The CLI writes origin `manual`. Removing a manual tag leaves other origins intact. |

`photo_files` connects to current locations by `(source_id, path)` at query time. This is a logical join. There is no foreign key from a Photos record directly to an asset. A Live Photo can therefore have multiple content hashes under one UUID.

Location rows retain the latest observation for each path and asset combination. Replacing a file preserves the previous combination as missing. Reobserving the same combination updates its row. The database cannot reconstruct every past directory listing.

### Storage and concurrency

- The selected database path comes from `--db`, then `MEDIA_HARVESTER_DB`, then `~/.media-harvester/catalog.sqlite3`. Only `scan` initializes an empty catalog. A new catalog uses write-ahead logging. Connections enable foreign keys and a 30-second lock timeout.
- The initialization transaction sets `PRAGMA user_version=1`. Existing catalogs must report version 1 and contain the `assets` table. This is a minimal compatibility check. There is no migration runner.
- Scans acquire a nonblocking lock on a sibling file with the suffix `.lock`. POSIX uses `flock` and native Windows uses `msvcrt.locking`. The open handle holds the lock. The file can remain after a clean exit.
- The lock serializes scans per catalog. Manual tag writes rely on SQLite transaction locking. The browser opens a fresh connection with `query_only=ON` and starts a read transaction for each data request. Separate requests may observe different commits.
- Scan and first-seen timestamps use UTC ISO 8601 strings with second precision. File times use integer nanoseconds. Capture dates retain their source representation and may lack a time zone.

## Source readers

| Input | Read path and failure behavior |
| --- | --- |
| Ordinary directory | `os.scandir` traverses directories, skipping dot-prefixed entries, symbolic links, Windows junctions and nested Photos packages. An inaccessible directory or a directory flagged as remote records an error. |
| Windows sync file | The [Windows file attributes](https://learn.microsoft.com/en-us/windows/win32/fileio/file-attribute-constants) for offline, recall-on-open or recall-on-data-access identify placeholders. The combined mask is `0x441000`. Native macOS folder scans also check the dataless flag. |
| Windows drive mounted in WSL | On standard `/mnt/<letter>/` paths, [wsl.py](../media_harvester/wsl.py) converts paths with `wslpath` and streams PowerShell directory metadata through a pipe. The stream carries attributes, size, Windows UTC ticks and relative name. Ticks convert to Unix nanoseconds with `(ticks - 621355968000000000) * 100`. A failed bridge aborts enumeration. |
| Explicit `.photoslibrary` root | [photos.py](../media_harvester/photos.py) reads `PhotosDB(...).photos()`. Referenced records stay unlinked. Managed paths must resolve inside the package. A reported original path gives `local` status. Without it, the reader uses `cloud-only` when `incloud` is true and `unavailable` otherwise. File access failures are scan errors. |

Folder discovery uses the [extension map](../media_harvester/media.py) to assign `image`, `video` or `audio`. A matching extension permits hashing even if decoding fails. Mac Photos supplies the original filename and kind. Companion filenames use the original stem with the companion extension.

`probe` shares folder enumeration and counts the first N file entries, including unsupported extensions. It bypasses the database, media decoders and Photos database adapter. Use it to inspect availability in a folder. A sample does not estimate the composition of a whole library.

## Scan lifecycle

The [scanner](../media_harvester/scan.py) processes one source per invocation.

1. Resolve the root, reject a catalog inside the source, acquire the scan lock and validate the source binding. Distinct sources cannot overlap. The WSL path check also guards against duplicate registrations using different case.
2. Insert or reuse the source, insert a scan with a start time and commit. A failure before registration may leave no scan row.
3. Load Photos records or count recognized folder entries for an ETA unless the folder scan uses `--no-count`. Enumerate records. Save folder placeholders as `photos` rows without opening the file. For local media, use the identity procedure below and update the corresponding location. Replace the Mac photo record and its role links after processing its files.
4. Commit at multiples of 100 processed media entries for folders or 100 Photos records for libraries. Progress and recoverable errors go to standard error. The final scan summary goes to standard output.
5. Confirm that the root still has the same filesystem identity as at the start. On a clean traversal, mark unseen present locations missing, remove stale sync records for this source and update `last_complete`. Record finish time and error count, then commit.

| Outcome | Durable state | Recovery |
| --- | --- | --- |
| Clean finish | Observed changes and reconciliation are committed. | A later scan reuses unchanged locations. |
| Recoverable per-item errors | Successful observations are committed. Unseen paths and stale inventory are retained. The prior `last_complete` stands. | Resolve the errors and repeat the scan. |
| Interrupted run or fatal error after registration | Earlier commits survive. The pending transaction rolls back and the scan has no finish time. | Start the same scan again. Enumeration starts at the root and reuses committed fingerprints. |

Reconciliation only governs *unseen* entries. An observed replacement or a new folder placeholder can retire an earlier current location even during a partial run. A source that is simply disconnected retains its observations. A different drive already mounted at the same path before the scan can pass the root check.

## Scan telemetry

[monitor.py](../media_harvester/monitor.py) tracks wall time with a monotonic clock. One reporting thread samples in-memory progress every five seconds, including during long reads. Only the scanner touches its SQLite connection. The scanner emits start, count, checkpoint, warning, error and terminal events as applicable. Checkpoints follow the database commit. A final event follows transaction completion or rollback. A hard process kill can leave the log without a terminal event.

The item rate uses time since startup excluding the count pass until 101 completion timestamps are available. It then uses the latest 100 intervals. This limits the effect of early cache hits on a resumed scan. Stage totals include setup, counting, discovery, file checks, streaming reads, hashing, metadata and catalog work. These are wall-clock measurements. The metadata stage includes any reads by decoders. Windows enumeration can overlap processing through a pipe.

Telemetry stays in a rotating JSONL file beside the catalog. No schema migration is required. The status reader matches source, scan ID and start timestamp, then checks completion and lock state. If events have expired, it derives counts from locations and inventory rows for the latest run of that source. The status monitor closes its read transaction before sleeping. See the [CLI fields](cli-reference.md#status-and-logs).

## Content identity and metadata

The reuse fingerprint consists of byte size, `st_mtime_ns`, `st_ctime_ns` and the string `device:inode`. The current row for the same source and path must match every field. `--verify` bypasses reuse. Filesystems differ in timestamp meaning and precision, so reuse alone cannot detect every possible change.

For a new or changed file, the scanner opens a regular file for reading, checks the open descriptor against the initial fingerprint, streams SHA-256 in 1 MiB chunks and looks up the digest. It checks the descriptor and path again before accepting the result. A changed fingerprint raises a scan error.

- A new digest creates an asset. An existing digest reuses the asset and its stored kind. A verification pass refreshes optional metadata when inspection returns data.
- Pillow reads the format, oriented dimensions and available EXIF capture time. It derives an image difference hash and average RGB color. `pillow-heif` adds HEIF decoding.
- When available, `ffprobe` reads audio or video from standard input with the pipe protocol and a 30-second timeout. It attempts to capture format, duration in seconds, creation time and first video stream dimensions. Non-seekable input limits some formats.
- Decoder errors yield empty metadata and leave byte matching available. The scanner derives labels per location. The query layer combines current location labels, Photos keywords, favorite status and manual tags.

### Location and inventory transitions

| Observation | Current location | Sync inventory |
| --- | --- | --- |
| Folder file is local | Upsert for its digest and retire a different prior digest at this path | Delete a prior placeholder at that path |
| Folder file is a placeholder | Retire the present location at this path | Upsert reported size, relative path and modification time |
| Mac record has managed files | Track each available file by digest and path | Retain the UUID and rebuild role links |
| Entry disappears during a clean rescan | Mark any unseen location missing | Remove the unseen record and its links |

## Matching and queries

[query.py](../media_harvester/query.py) calculates location counts over `present=1`, including offline sources. `duplicates` requires more than one path. `single` requires exactly one distinct source. `missing` requires no present locations. Source filtering selects an asset while preserving its complete set of locations.

**Filename candidates.** Normalize the filename stem with Unicode NFC and case folding. Strip common copy prefixes and suffixes such as `(1)`, `edited`, `resized` or dimension strings. Keep camera sequence numbers. A candidate requires equal kind and equal normalized stems of at least three characters. This comparison works for images, video and audio.

**Visual candidates.** Resize the oriented image to 9 × 8, convert to grayscale and compare each pixel with its right neighbor to produce 64 bits. Store 16 hex digits and a packed RGB mean. Divide the hash into five disjoint bands of 13, 13, 13, 13 and 12 bits. If at most four bits differ, one band must agree. Look up assets sharing at least one band, then require all three conditions.

| Check | Current threshold |
| --- | --- |
| Number of differing hash bits | At most 4 of 64 |
| Absolute value of `(new aspect ratio / previous aspect ratio) - 1` | At most 0.05 |
| Largest absolute difference across average red, green and blue values | At most 24 per 8-bit channel |

`similar` emits distinct asset pairs with the applicable filename and visual reasons. `cloud-matches` joins remote records to present locations by stem and kind, then annotates agreement or disagreement when a nonzero size was reported. Neither operation changes catalog identity.

Similarity indexes are built in memory per query. Common filenames and nearly uniform images can create large candidate groups, with quadratic comparisons in the worst case. Deep pages repeat earlier work. Use narrower media types and small initial result sets when investigating performance.

## Browser and integration interfaces

The [HTTP service](../media_harvester/web.py) listens on `127.0.0.1`. It serves the bundled HTML, CSS and JavaScript, plus the following internal GET routes.

| Request | Response |
| --- | --- |
| `/api/status` | Latest scan snapshot or null for an empty catalog. The UI polls every five seconds. |
| `/api/stats` | CLI statistics plus `images`, indicating whether Pillow loaded |
| `/api/items?view=all&kind=image&page=0` | Object with `items` and `more`. Accepts `view`, `source`, `kind`, `q` and zero-based `page`. Reads up to 37 rows to return 36 and determine whether another page exists. |
| `/preview/42` | JPEG for integer asset ID 42 if an eligible image location is reachable, otherwise 404 |

The service checks Host and the fetch-site header when present, sets same-origin resource policy and disables caching. The service has no login or write routes. It returns 400 for invalid query values it rejects, 403 for rejected origins or hosts, 404 for unknown paths or unavailable previews and 503 for handled I/O or SQLite failures.

Preview work is limited to two concurrent decodes. For each candidate location, the server checks containment, the stored fingerprint, availability and the open descriptor. It can fall back to another copy. It generates an oriented JPEG up to 600 × 600 in memory, clears image metadata and returns it with `Cache-Control: no-store`. The browser requests previews for current images with a stored visual hash.

For scripts, prefer the [CLI export formats](cli-reference.md#export-records). Asset IDs are internal to one catalog. Use full SHA-256 values for cross-export comparisons and preserve the source alongside any sync record key.

## Verification

Run `python -m unittest -v` from the project root in an activated environment. The [test suite](../tests/test_harvester.py) uses temporary catalogs, checks identity and scan recovery, simulates sync transitions and Mac Photos records, and tests HTTP responses on loopback. Image tests require the corresponding optional decoder.

For platform acceptance, use a small test folder with a known local file and a placeholder, then compare `probe` with the inventory after a scan. For Mac Photos, check an original, a Live Photo, a referenced item and a cloud-only record against a real library. A fixture test cannot verify the permissions or database layout of a specific Mac.
