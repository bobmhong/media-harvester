# Proposal for Google Drive inventory and selective verification

**Status** — Proposed. The commands below describe planned behavior.

**First milestone** — Browse the media under `/mnt/g/My Drive` and compare it with the existing Amazon and iCloud inventories while keeping original file contents unopened.

## Why use a separate scan mode?

A metadata probe of ten entries in `My Drive/Videos` found nine supported media files. Windows flagged none as placeholders. That sample leaves their offline availability uncertain. The current scanner opens files it considers local for hashing and media inspection. On a streamed Google Drive, those reads can trigger downloads.

## 1. Register the source and inventory directory entries

Proposed first run in WSL

```bash
media-harvester scan "/mnt/g/My Drive" --name GoogleDrive --metadata-only
```

- Use the existing WSL directory reader to collect relative path, filename, media kind, reported byte size, modification time and Windows availability flags. Preserve unknown values. Directory listings may use the network.
- Default recognized Google Drive roots and their descendants to metadata-only. Persist this policy per source. A later scan with the flag omitted keeps the policy. Reject `--verify` for this source and direct the user to selective verification. Custom mount points need explicit registration.
- Store observations by source and relative path in a separate inventory table with a scan ID and optional verified asset link. Keep unverified records out of exact-copy counts, backup coverage and repeated-byte estimates.
- Skip content reads, hashes, media inspection and previews during inventory. A browser request must also respect the source policy, including after verification. Use an eligible local copy from another source for a preview when available.
- On a changed observation, clear the current verification link and retain the old observation as history. Reconcile unseen paths only after a successful scan. Preserve prior observations after interruption or a directory error.

## 2. Review candidates across sources

Add a searchable Google Drive inventory with source and media-type filters. Reuse filename normalization, preserve camera sequence numbers and compare entries of the same media kind. Show both source paths, reported sizes and the reason for each suggested pair.

| Review group | Evidence | Suggested action |
| --- | --- | --- |
| Same name and size | Matching normalized stems and equal known sizes | Prioritize for byte verification |
| Same name, different size | Matching stems and unequal known sizes | Review possible edits or alternate exports |
| No filename match | No matching stem in the selected sources | Check for renamed copies or a gap in coverage |

Show **Size unknown** when a name matches but either size is unavailable. Keep ambiguous pairs visible. An iCloud placeholder can supply a filename and reported size. Exact verification requires available bytes on both sides and equal SHA-256 hashes. A hash match records observed identical content. Backup coverage also depends on source availability and independence.

## 3. Verify only a reviewed selection

Keep the browser read-only. Let the user select individual items and save a local selection manifest from the browser. A separate CLI command would review that manifest and require explicit confirmation before opening originals.

1. Resolve catalog IDs against the registered source. Show paths, file count and combined reported size. Start with limits of **25 files and 500 MiB** per batch. Reject over-limit batches and exclude unknown sizes.
2. Recheck containment, link status, size and modification time before opening each selected file. Skip changed or unavailable entries and report them for review. Require fresh confirmation if the selection changes.
3. Hash the selected streams with the existing SHA-256 reader. Enforce byte limits during reads and check the file fingerprint again before saving a result. Record per-file outcomes and retain completed work after interruption.
4. Display verified locations, mismatches, skipped entries and failures separately. The limits cover data read by Media Harvester. Google Drive controls caching, prefetching and actual network traffic.

## Acceptance checks

- Use synthetic entries with ordinary local-looking flags and cloud flags. Make the test fail on any original-file open during inventory, rescan, search, comparison or preview. Check that unverified records never inflate copy counts.
- Test name collisions, unknown sizes, edited names, changed files, missing drives and interrupted rescans. Verify that a plain rescan keeps the source policy.
- Test canceled verification, oversized batches, paths outside the source, files that change during hashing and a selected file identical to a known Amazon asset.
- Pilot metadata-only inventory on a small Drive folder. Compare the listing with File Explorer and review the Amazon candidates before authorizing any content reads.

The first release can deliver steps 1 and 2 together. Step 3 adds the explicit download decision after the user has reviewed the inventory.
