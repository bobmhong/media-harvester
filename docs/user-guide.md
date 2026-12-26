# Media Harvester user guide

[Home](../README.md) · [CLI reference](cli-reference.md) · [Architecture](architecture.md) · [Technical design](technical-design.md)

Use this guide to compare iCloud Photos with an Amazon Photos download, a Google export or another drive. Media Harvester records what it finds in a local catalog. It leaves your files where they are. A scan does not make a backup.

**Start here** if you already have the project environment on WSL. Open a terminal in the project directory and run `source .venv/bin/activate`. Continue with the [practice run](#practice-with-two-test-folders) or [scan your folders](#compare-icloud-and-an-amazon-backup-on-wsl).

## Installation

Use Python 3.10 or newer. Run the installation commands from the directory containing `pyproject.toml`. Choose one environment for each catalog. WSL, Windows and macOS use different file paths. Their catalogs do not automatically merge.

### WSL or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[heic]'
media-harvester --help
```

If creating the environment fails because `ensurepip` is unavailable, a recent system pip can install into a virtual environment without it.

```bash
python3 -m venv --without-pip .venv
python3 -m pip --python .venv install pip -e '.[heic]'
source .venv/bin/activate
```

For Windows drives under WSL, keep Windows interoperability enabled. The scanner uses `wslpath` and `powershell.exe` to read file availability under standard paths such as `/mnt/c/` and `/mnt/f/`.

### Native Windows PowerShell

Use a Windows checkout and Windows paths. These commands work without activating the environment.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[heic]'
.\.venv\Scripts\media-harvester.exe probe --icloud --limit 10
```

When ready, check the drive letter and run the scans.

```powershell
.\.venv\Scripts\media-harvester.exe scan --icloud
.\.venv\Scripts\media-harvester.exe scan 'F:\backup\Amazon_Photos_Downloads' --name Amazon
.\.venv\Scripts\media-harvester.exe serve
```

In later examples, replace `media-harvester` with `.\.venv\Scripts\media-harvester.exe` when using this setup.

### macOS

For direct access to a Mac Photos library, install the Photos extras, which include [OSXPhotos](https://rhettbull.github.io/osxphotos/API_README.html). For ordinary folders alone, the `heic` extras suffice.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[photos]'
media-harvester --help
```

Continue with [Mac Photos](#scan-a-mac-photos-library).

## Practice with two test folders

This optional Bash example works in an activated environment with image support. It creates a tiny image, copies it to a second folder with a different name and puts a separate catalog in a temporary directory. It never points at your photo library.

```bash
demo=$(mktemp -d)
mkdir "$demo/Camera" "$demo/Backup"
python -c 'from PIL import Image; import sys; Image.new("RGB", (32, 32), "teal").save(sys.argv[1])' "$demo/Camera/IMG_2042.png"
cp "$demo/Camera/IMG_2042.png" "$demo/Backup/renamed.png"
media-harvester --db "$demo/demo.sqlite3" scan "$demo/Camera"
media-harvester --db "$demo/demo.sqlite3" scan "$demo/Backup"
media-harvester --db "$demo/demo.sqlite3" stats
media-harvester --db "$demo/demo.sqlite3" list duplicates
```

Expect `assets` to be 1, `files` to be 2, `duplicates` to be 1 and `single` to be 0. The duplicate listing should show both paths under one hash. Run the second scan again and look for `reused` equal to 1. To view this example in a browser, use `media-harvester --db "$demo/demo.sqlite3" serve --no-open` in the same terminal.

## Compare iCloud and an Amazon backup on WSL

### 1. Check the sources

Connect the backup drive and confirm that the directory contains the export you intend to scan. If the export is archived, unpack it first. Select the actual media folders and avoid adding both a parent and a child as sources.

```bash
media-harvester probe --icloud --limit 10
media-harvester probe /mnt/f/backup/Amazon_Photos_Downloads --limit 10
```

The probe reports the resolved root, entries inspected, local media, placeholders and other files. It does not create a catalog or read media contents. The sample covers the first entries encountered. Ten placeholders in the sample tell you nothing conclusive about the rest of the folder.

`--icloud` looks under Pictures for `iCloud Photos/Photos`, then `iCloud Photos/Downloads`, then `iCloud Photos`. If detection fails, use the actual folder path from File Explorer translated into WSL form. For instance, a path on drive C starts with `/mnt/c/`. Use the same spelling on later scans.

### 2. Build the catalog

The scanner recognizes common image, RAW, video and audio extensions including HEIC, JPEG, DNG, MOV, MP4, MP3 and FLAC. See the [complete extension list](../media_harvester/media.py). The first scan can take a while, especially for large videos on an external drive. Keep the drive connected. The following commands use the default catalog and give each source a stable name.

```bash
media-harvester scan --icloud
media-harvester scan /mnt/f/backup/Amazon_Photos_Downloads --name Amazon
media-harvester stats
```

The first command names its source `iCloud`. Check that each summary reports zero errors. `hashed` counts local files read, `reused` counts unchanged observations and `placeholders` counts media entries that the scanner identified as remote. The scanner saves a batch every 100 processed items and prints progress every five seconds.

### 3. Open the browser

```bash
media-harvester serve --no-open
```

Keep the terminal running and open [the local library](http://127.0.0.1:8765/) in your Windows browser. Use Ctrl+C in the terminal to stop the server. If the port is busy, add `--port 8766` and use the URL the command prints.

Choose a source, enter a search term or select a media type. Select a card to open its details. On a pair, each card opens separately. The sidebar totals cover the catalog, while the grid shows filtered results. Use **Refresh** to reload after running a scan or changing a tag in another terminal.

### 4. Decide whether a backup exists

Start with **Sources**. Check the latest successful date, local count, cloud count and status for each source. **Connected** means the root directory is reachable. Verify the drive itself before making storage decisions.

| What you want to know | Where to look | What to check |
| --- | --- | --- |
| Which files have identical bytes? | **Exact copies** | Open the card and check all current paths and source names. Two paths on the same drive can appear here. |
| Which files may need another backup? | **One source** | Look for a second independent copy elsewhere. A file with two paths in one source also appears under **Exact copies**. |
| Which cloud files might be in the export? | **Cloud matches** | Compare names and reported sizes. An equal size alone cannot verify a copy. |
| What still needs local bytes? | **Cloud only** | Inspect the sync status. Placeholder and cloud-only records have no verified original at that location. |
| Is this an edit, resize or repeated filename? | **Possible matches** | Review the reason and both items. A lower visual distance indicates fewer image hash differences. |
| What happened to a previously seen file? | **Missing** | Check the old path, search for the filename and look for a placeholder. A missing record alone does not prove deletion. |

For example, `IMG_2042.HEIC` in iCloud and `IMG_2042 (1).HEIC` in Amazon may appear as a cloud match. To verify that particular pair, make the iCloud file available locally in File Explorer, wait for sync to finish and rerun `media-harvester scan --icloud`. If the hashes agree, **Exact copies** will show both paths. If they differ, inspect **Possible matches**. Different encodings or edited metadata can change a hash even when the images look identical.

See [Apple’s instructions for keeping Windows photos downloaded](https://support.apple.com/en-gb/guide/icloud-windows/icw524278130/icloud). The scanner does not change pinning or request cloud downloads. Sync clients may still fetch data when files are opened, especially on custom mounts that hide availability flags. Use a downloaded export if you need to avoid that behavior.

## Monitor and resume a scan

The scan prints the current stage and filename, progress, elapsed time, estimated time remaining, throughput and errors. The browser also shows the latest scan above the grid. Expand it to see where the time goes. If you upgraded while the browser server was running, restart `serve` to load the new routes.

From a second terminal, activate the same environment and choose the same catalog. Run one of these commands.

```bash
media-harvester status --source Amazon --watch
media-harvester status --source Amazon
media-harvester logs --source Amazon --errors
media-harvester logs --limit 5
```

**Stopping and restarting.** Ctrl+C in the monitor stops only the monitor. Ctrl+C in the scanner interrupts the scan. To resume the Amazon example, run the same command again.

```bash
media-harvester scan /mnt/f/backup/Amazon_Photos_Downloads --name Amazon
```

The scanner walks the folder again and reuses saved hashes for unchanged files. Leave off `--verify`. If a scan stopped at 1,142 processed and 1,100 committed, the last 42 items can require another pass. Failed files are retried. Items and bytes in a progress report include work since the last commit.

**Estimating time.** Folder scans count supported entries in a metadata-only pass before processing them. Add `--no-count` to skip this pass and start processing immediately. The ETA can change sharply when a restart moves from cached files to new ones, or when a large video follows small images. A count can also change if a sync client modifies the folder mid-scan.

**Diagnosing a slow scan.** Compare the stage times in `status`. A high `reading` time points to file I/O during hashing. A high `metadata` time includes image decoding, visual matching features and audio or video inspection. A high `counting` or `discovery` time points to directory enumeration. A folder of placeholders can finish quickly because the scanner never hashes their contents.

**Finding errors.** The default rotating log is `~/.media-harvester/catalog.sqlite3.scan.log`. It contains JSON Lines with timestamps, sampled filenames, source names and error details. Keep it private. See [status and logs](cli-reference.md#status-and-logs) for retention and filters. Older scans can show saved counts only. Logging cannot recover their original terminal error messages.

## Scan a Mac Photos library

Choose the actual `.photoslibrary` package. A normal folder scan skips packages nested inside it. Give the terminal permission to read the library if macOS requests it.

```bash
media-harvester scan "$HOME/Pictures/Photos Library.photoslibrary" --name MacPhotos
media-harvester list inventory --source MacPhotos --limit 10 --jsonl
media-harvester serve
```

In **Sync inventory**, look for the original filename, title, date, albums, keywords, favorite state and Photos UUID. The scanner reads managed originals. Available Live Photo videos and RAW companions have their own content hashes linked to the same UUID.

| Status | Meaning |
| --- | --- |
| `local` | Photos supplied a managed original path. Inspect **All assets** for its local content. |
| `cloud-only` | Photos reports a synced original and supplies no local original path. |
| `unavailable` | No original path and insufficient evidence to call it cloud-only. |
| `referenced` | Photos points outside the managed library. Scan the external media folder separately. |
| `placeholder` | A synced folder entry was flagged as remote. This status also appears in inventory for folder scans. |

With [Optimize Mac Storage](https://support.apple.com/guide/photos/phta9b4673b4/mac), some originals may only be available through iCloud. The catalog reflects local Photos metadata as of the scan. To compare a Mac library with an export, scan the export on the same Mac into the same catalog.

## Maintain your library

**Refresh a source.** Confirm the correct drive is mounted at its usual path, then repeat the original scan command. An empty mount directory can look like a genuinely empty source. If a scan stops early, reconnect the drive or resolve the error and repeat. Saved batches are reused. Do not assume an incomplete scan proves that a path is gone.

**Verify content again.** Add `--verify` to the original scan command to reread available files and refresh supported metadata. This is useful after installing a decoder. It can take as long as the initial scan.

**Tag and export.** Run `media-harvester list --limit 5` to find a hash prefix. Replace `HASH_PREFIX` below with the prefix printed for the asset you chose.

```bash
media-harvester tag HASH_PREFIX family
media-harvester list --search family
media-harvester tag HASH_PREFIX family --remove
```

Only manual tags can be removed this way. The scanner also derives `camera-name`, `screen-capture`, `thumbnail-name` and `small-image`. The last applies to images whose longest side is at most 640 pixels. See [export records](cli-reference.md#export-records) for JSONL examples.

**Protect the catalog.** Keep `~/.media-harvester/catalog.sqlite3` or your chosen database outside the media roots. Stop all Media Harvester processes before making a file copy. Preserve any accompanying SQLite journal files together with the database. A catalog backup preserves metadata and tags. Back up the original media separately. The browser has no login, so run it only on a trusted machine.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Command not found | Activate the project environment or run `.venv/bin/media-harvester --help` from the project root on WSL. |
| No catalog found | Run `scan` first. Check the operating environment and use the same `--db` path for every command. A probe creates no database. |
| Cannot read Windows sync flags | Check that `powershell.exe` and `wslpath` work from WSL. Use standard drive mounts or run the native Windows installation with its own catalog. |
| Source overlaps or name already assigned | Read `media-harvester stats` and reuse the recorded name and path. Select a separate folder for another source. |
| Zero local assets | Check **Cloud only**, file extensions and scan errors. Unpack ZIP archives. A folder scan under Pictures skips Mac Photos packages. |
| Preview missing | Reconnect the drive and refresh. Install image support, restart the server and rescan with `--verify` if needed. Audio, video, remote records and unsupported image formats lack previews. |
| Scan incomplete or catalog locked | Check for another running scan and the errors printed in its terminal. Wait for the writer or repeat the failed scan after fixing the reported issue. A leftover `.lock` file alone does not indicate an active scan. |
| Browser shows old counts | Finish the CLI scan and click **Refresh**. If you selected another database, restart `serve` with that `--db` argument. |

See the [CLI reference](cli-reference.md) for exact flags, output fields and return codes.
