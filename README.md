# Media Harvester

Build a searchable local catalog of photos, video and audio across drives, synced folders, downloaded exports and Mac Photos libraries. Media Harvester groups identical files by SHA-256 and lists every observed location. It keeps potential matches separate so you can review them before deciding what to keep.

The CLI writes the catalog and manual tags. The browser is read-only. Originals stay in place. No cloud account credentials, AI service or background job are required.

## Documentation

| I want to… | Start here |
| --- | --- |
| Install the tool, compare iCloud with Amazon Photos or troubleshoot a scan | [User guide](docs/user-guide.md) |
| Check a command, understand the counts or export JSONL | [CLI reference](docs/cli-reference.md) |
| Understand the system boundaries and design decisions | [Architecture](docs/architecture.md) |
| Work on the SQLite schema, scanning, matching or browser API | [Technical design](docs/technical-design.md) |
| Review the proposed metadata-only workflow for Google Drive | [Google Drive proposal](docs/google-drive-proposal.md) |
| Compare cloud API access and metadata across four providers | [Cloud metadata spike](docs/cloud-metadata-spike.md) |

## First run on WSL

From the project directory, activate the installed environment and sample the Windows iCloud folder. A probe reads directory metadata and creates no catalog. To try the workflow without touching your collection, use the [two-folder practice run](docs/user-guide.md#practice-with-two-test-folders).

```bash
source .venv/bin/activate
media-harvester probe --icloud --limit 10
```

When ready, confirm that the correct drive is mounted and adjust the Amazon export path if needed. The initial scan reads all available supported media, including large videos.

```bash
media-harvester scan --icloud
media-harvester scan /mnt/f/backup/Amazon_Photos_Downloads --name Amazon
media-harvester stats
media-harvester serve --no-open
```

Open [the local library](http://127.0.0.1:8765/) in a Windows browser. Stop the server with Ctrl+C. Repeat the same scan commands to refresh a source, then click **Refresh** in the browser.

## Monitor or resume a scan

The terminal and browser update every five seconds. Run these commands from another terminal with the same environment and catalog.

```bash
media-harvester status --source Amazon --watch
media-harvester logs --source Amazon --errors
```

After Ctrl+C, repeat the original scan command with the same name and path. Leave off `--verify` to reuse saved hashes. See [monitoring and recovery](docs/user-guide.md#monitor-and-resume-a-scan) for estimating time, reading stage timings and locating the rotating log.

## Installation

Use Python 3.10 or newer. In a new WSL or Linux checkout, install the CLI with HEIC, image matching and preview support.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[heic]'
```

See [installation options](docs/user-guide.md#installation) for native Windows PowerShell, macOS and WSL systems without `ensurepip`. The standard-library CLI can also run from a checkout with `python3 -m media_harvester`. Image analysis requires the optional codecs.

### iCloud for Windows

The scanner uses Windows attributes to identify placeholders. These entries appear under **Cloud only**. Use **Cloud matches** to look for local files with similar names and compare reported sizes. See [the iCloud and Amazon walkthrough](docs/user-guide.md#compare-icloud-and-an-amazon-backup-on-wsl) for how to verify a particular pair.

### Mac Photos

Install the `photos` extras on a Mac and pass the `.photoslibrary` package directly. The reader collects Photos metadata and links available original files and companions. See [Mac Photos setup and record states](docs/user-guide.md#scan-a-mac-photos-library).

## Reading the catalog

Start by checking **Sources** for incomplete scans and offline drives. **Exact copies** counts assets with identical bytes at multiple paths. **One source** highlights assets seen in only one named collection. Both can include the same asset. Copies on one physical disk may share a single point of failure.

See [the review workflow](docs/user-guide.md#4-decide-whether-a-backup-exists) and [all eight views](docs/cli-reference.md#list).

## Privacy and future integrations

The default database is `~/.media-harvester/catalog.sqlite3`. Keep it outside the scanned folders. The browser listens on `127.0.0.1` with no login and generates previews on demand. Use a trusted computer. The catalog and [JSONL exports](docs/cli-reference.md#export-records) can contain private paths and metadata. No external analysis runs automatically.

## Development

Run `python -m unittest -v` in the activated environment. Tests use temporary catalogs, synthetic media and platform fixtures. The HTTP test requires loopback access. See [verification](docs/technical-design.md#verification) for platform-specific checks.
