# Media Harvester architecture

[Home](../README.md) · [Technical design](technical-design.md) · [User guide](user-guide.md) · [CLI reference](cli-reference.md)

Media Harvester answers two questions about a collection.

- **Where have I seen these exact bytes?** The scanner reads available files and groups paths by content hash.
- **Which other items deserve a closer look?** The catalog uses names, image features and sync metadata to suggest matches, even when an original is offline.

## System boundary

A user runs one Python application on the computer that can see the sources. The CLI can build and query a SQLite catalog without a server. The optional browser runs on the same computer and reads that catalog through a loopback HTTP service.

```mermaid
flowchart LR
    subgraph inputs["Sources"]
        folders["Folders, drives and exports"]
        sync["Windows sync folders"]
        photos["Mac Photos package"]
    end
    subgraph local["Media Harvester on one computer"]
        adapters["Folder, WSL and Photos readers"]
        scanner["Scanner and media inspection"]
        catalog[("SQLite catalog")]
        queries["Queries and match suggestions"]
        cli["CLI"]
        server["Loopback HTTP server"]
    end
    folders --> adapters
    sync --> adapters
    photos --> adapters
    adapters -->|entries and sync state| scanner
    cli -->|scan| scanner
    scanner -->|observations| catalog
    cli -->|manual tags| catalog
    catalog --> queries
    queries --> cli
    queries --> server
    server -->|metadata and JPEG previews| browser["Local browser"]
    cli -->|optional export| export["JSONL file"]
```

The operating system or an existing sync client makes files visible. The application does not sign in to a cloud provider, pin files, move originals or maintain a backup. Reads can still cause activity in the sync client. A downloaded export gives the scanner a stable local input.

## How the parts fit together

| Responsibility | Entry points | Design consequence |
| --- | --- | --- |
| Start operations | [cli.py](../media_harvester/cli.py) | Commands select the catalog and source. No background job watches for changes. |
| Discover files | [platforms.py](../media_harvester/platforms.py), [wsl.py](../media_harvester/wsl.py), [photos.py](../media_harvester/photos.py) | Each platform supplies its own evidence about availability. A WSL scan of a Windows drive uses Windows attributes. |
| Identify content | [scan.py](../media_harvester/scan.py), [media.py](../media_harvester/media.py) | The scanner owns hashing, rescans and error handling. Optional decoders supply richer metadata. |
| Persist observations | [catalog.py](../media_harvester/catalog.py) | One SQLite file holds identities, paths, sync records, scan history and tags. |
| Track scans | [monitor.py](../media_harvester/monitor.py) | The CLI and local browser read progress snapshots from rotating local logs, with SQLite counts available for older scans. |
| Derive views | [query.py](../media_harvester/query.py) | CLI and browser share copy counts, filters and match rules. Suggestions are computed on demand. |
| Review assets | [web.py](../media_harvester/web.py), [browser files](../media_harvester/static/) | The browser can request a preview by asset ID. The server chooses and checks a local path. |

## Why identities and observations are separate

Suppose an iCloud folder reports `IMG_2042.HEIC` as a placeholder and an Amazon download contains `IMG_2042 (1).HEIC`. The following sequence illustrates what the catalog can establish.

| Event | What the catalog knows | What the user sees |
| --- | --- | --- |
| Scan iCloud | One sync record with a name and reported size | Cloud only |
| Scan Amazon | One SHA-256 identity and one local path | One source and a possible Cloud matches pair |
| Make the iCloud file local and rescan | If the hashes agree, one identity has two current locations | Exact copies across two sources |
| If the hashes differ instead | Two identities remain separate even if the pictures look alike | Possible matches because the names normalize to the same stem |
| Disconnect the Amazon drive | Its previous observations remain available | Offline status, with counts based on the last scan |

An **asset** represents a byte sequence. A **location** records an observation of those bytes at a relative path inside a named **source**. A source is a logical collection. Two sources might occupy the same physical drive. A **sync record** can exist without a local file and cannot establish a second copy by itself.

## Runtime decisions and trade-offs

- **One local catalog.** SQLite keeps setup small and supports offline review. Absolute source roots tie each catalog to its environment. There is no cross-machine merge or automatic path translation between Windows, WSL and macOS.
- **Incremental scans.** The scanner reuses a prior hash when the location fingerprint agrees. This saves I/O on large drives. A forced verification rereads available content when the user needs fresh evidence.
- **Recoverable batches.** A scan commits work in batches. Readers can see partial progress. Only a clean finish reconciles unseen paths. The latest scan status and last successful scan date explain how current the counts are.
- **Local previews.** JPEG previews are created in memory on demand. The catalog stays small and holds no preview cache. At least one compatible, unchanged local copy must be reachable.
- **Optional image and media tooling.** Basic inventory and byte matching work without codecs. Pillow, HEIF support and `ffprobe` improve metadata where available. The Mac library reader requires OSXPhotos.
- **Review before action.** Exact copies can be intentional backups. Visual and filename matches are suggestions. The browser has no write operations and the CLI has no media deletion command.

## Privacy and future integration

The catalog and scan logs can reveal filenames, full source paths, capture dates, albums, keywords and personal tags. Anyone able to read the database or reach the local service can see sensitive details. Use a trusted machine and keep the catalog and exports outside shared or synced directories.

The implemented handoff for automation is [JSONL export](cli-reference.md#export-records). An optional future coding agent or API could consume a user-selected subset and propose labels. A future design should keep full SHA-256 identifiers for local assets, preserve the origin of each suggestion, and require explicit selection of any fields or previews sent off-device. Remote-only records need their own source and record key until their bytes can be read.

No model runs today. There is no automatic export, AI tag importer or external analysis API. The current HTTP routes serve the local browser. See the [technical design](technical-design.md) for record shapes, scan transitions and service limits.
