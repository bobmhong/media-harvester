# Cloud metadata discovery spike

**December 25, 2026 · Feasibility study · Proposed**

Can Media Harvester identify photos across services before downloading originals? **Start with Google Drive.** Its files API can supply a content checksum for some binary files. A matching SHA-256 in the Amazon export would identify the same bytes even after a rename. The first experiment should measure checksum coverage with the exact permission we intend to ship.

This review uses public developer documentation and the existing catalog design. Account-specific field availability, OAuth approval and provider-specific behavior still need validation.

## Access and evidence by provider

| Source | What an authorized app can discover | Best fit for this library |
| --- | --- | --- |
| Google Drive | List accessible files and folders, request stable IDs, parents, sizes, versions, checksums and available image or video details | Compare a selected My Drive subtree against local hashes, including the Amazon download |
| Google Photos | The Picker returns items the user selects. The Library API limits listing and search to items created by the requesting app | Import selected metadata after a policy review. Use an existing Takeout export for broader discovery |
| iCloud Photos | An authorized Apple device can query the synced Photos library with PhotoKit, including metadata for items whose originals reside in iCloud | Add a Mac metadata exporter that feeds the main WSL catalog |
| Amazon Photos | This review found no documented public consumer library listing API. Login with Amazon provides identity scopes | Use the local Amazon export as a source of content hashes. Revisit direct access if Amazon supplies a documented partner agreement and endpoints |

## Google Drive pilot

Request the restricted OAuth scope `https://www.googleapis.com/auth/drive.metadata.readonly` for a desktop client. This grant can see metadata across Drive. Choosing one folder narrows the app’s own traversal. Explain that distinction at consent. Review Google’s verification requirements before distribution. A per-file grant such as `drive.file` covers files the user has made available to the app and has different content permissions. [Drive scope guidance](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)

Start with the folder corresponding to `/mnt/g/My Drive/Videos`. Resolve it by Drive folder ID and confirm its parent because names can repeat. Use `files.list` with a parent constraint and `trashed = false`. Request an explicit field mask. The proposed request below shows the query parameters with a sample folder ID.

```text
GET https://www.googleapis.com/drive/v3/files
q='FOLDER_ID' in parents and trashed = false
spaces=drive
fields=nextPageToken,incompleteSearch,files(id,name,parents,mimeType,size,createdTime,modifiedTime,version,sha256Checksum,imageMediaMetadata(time,width,height,cameraMake,cameraModel),videoMediaMetadata(width,height,durationMillis),shortcutDetails(targetId,targetMimeType))
```

1. Fetch one page and report the fraction of binary media with a usable SHA-256, reported size, dimensions, capture time, camera information and video duration. Record field omissions and permission failures separately. Leave location, thumbnails and download links out of the request.
2. Compare available SHA-256 values with existing local assets. Count additional matches beyond filename and size, especially renamed files. Record conflicting sizes for investigation. If the scope omits checksums, keep metadata-only access and assess the value of the remaining fields.
3. For a larger run, traverse selected child folders by ID, follow every page token, and flag incomplete searches. Preserve shortcuts as links. A shortcut to the same object contributes no additional copy. Keep shared drives as a separate opt-in scope of work.
4. Capture a changes start token before baseline enumeration, replay changes after it and save the next token only after committing the results. Recheck subtree membership after folder moves. Treat lost access as unknown availability. Reconcile unseen objects only after a complete pass.

The Drive file resource describes optional fields. A file’s upload or modification time can differ from its camera capture time. Use a metadata request throughout the pilot and skip media, export and thumbnail requests. [File fields](https://developers.google.com/workspace/drive/api/reference/rest/v3/files) · [Listing and pagination](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/list) · [Tracking changes](https://developers.google.com/workspace/drive/api/guides/manage-changes)

## Google Photos

Since March 31, 2025, a new Library API integration can enumerate only its own app-created items. A user can grant `photospicker.mediaitems.readonly`, select existing items in a Picker session and let the app page through the selection. Each item can supply an ID, creation time, filename, MIME type, dimensions, camera details and exposure or video attributes. The documented Picker record lacks byte size and a content checksum. Use the selected metadata for candidate ranking and discard temporary media URLs. [API changes](https://developers.google.com/photos/support/updates) · [Picker scope](https://developers.google.com/photos/picker/reference/rest/v1/mediaItems/list) · [Picker fields](https://developers.google.com/photos/picker/reference/rest/v1/mediaItems)

Treat policy fit as a decision before implementation. Google restricts substitute galleries and face clustering. Review whether the specific cross-source comparison feature qualifies, including allowed retention and display. Keep these records out of future model processing pending separate review. [Google Photos developer policy](https://developers.google.com/photos/support/api-policy)

For an existing Takeout archive, test importing JSON sidecars for dates, descriptions and other available annotations. Preserve ambiguous associations for review. A new data export can include originals. Google’s Data Portability API uses archive jobs and signed downloads, which makes it a separate workflow from a metadata query. [Google export help](https://support.google.com/photos/answer/3024190) · [Portability workflow](https://developers.google.com/data-portability/user-guide/introduction)

## iCloud Photos

Apple’s supported route is a native PhotoKit reader on a device with library access. With iCloud Photos enabled, an authorized asset query can reflect the synced library. Read identifiers, capture and modification dates, dimensions, duration, media subtype, favorite state and album membership where accessible. Record the extent of library access. Keep image and video requests out of the inventory pass. Apple’s CloudKit API token targets an app container and provides no general iCloud Photos library enumeration. [PhotoKit fetches](https://developer.apple.com/documentation/photokit/fetching-objects-and-requesting-changes) · [CloudKit](https://developer.apple.com/documentation/cloudkit)

For a first experiment, add a metadata-only path to the existing Mac Photos adapter. Its current scan also hashes local originals. Export a small manifest with Photos UUID, original name, reported size, date, albums, keywords, favorite and reported cloud state. Import it on WSL under a separate source. Preserve identifier namespaces when comparing PhotoKit, OSXPhotos and Windows placeholders. Test an optimized original and a Live Photo before extending coverage. [Current Mac adapter](../media_harvester/photos.py)

## Amazon Photos

Login with Amazon documents account identity and profile data. The former Amazon Drive developer URL redirects to the general developer portal. I found no public consumer Amazon Photos scope and endpoint for listing the library. Partner-only access remains an open question. Require provider documentation of listing, permissions, fields and retention before building a connector. [Amazon profile scopes](https://developer.amazon.com/docs/login-with-amazon/customer-profile.html) · [Amazon developer portal](https://developer.amazon.com/amazon-drive)

Use the existing Amazon download as a reference collection. Inventory any available export sidecars separately and measure their coverage before defining a parser. Preserve the export date so the browser can distinguish a past download from a current cloud observation.

## Catalog changes and review rules

Extend the [metadata-only inventory proposal](google-drive-proposal.md) with a provider, local account alias, remote object ID, revision, parent IDs, last observation, scope coverage and a field origin for each imported fact. Keep local paths and remote objects separate. A synced path and its corresponding Drive record can represent one copy.

| Evidence | Review outcome |
| --- | --- |
| Provider SHA-256 equals a local SHA-256 and available sizes agree | Show a provider-reported content match with the observation date and revision. Keep local byte verification and backup counts separate. |
| Same capture time, dimensions and camera details despite different names | Suggest a renamed or re-encoded candidate. Allow for time zone uncertainty and burst shots. |
| Same filename with a different size or digest | Show both records for variant review. Preserve both identities. |
| Missing fields, limited access or an incomplete listing | Mark coverage unknown. Retain previous observations and show the scope of the gap. |

Use a local desktop OAuth flow with PKCE and a system credential store. Keep tokens, authorization codes, signed URLs and raw API responses out of logs and exports. Provide disconnect and local metadata removal controls. Retry transient errors with bounded backoff. Stop on revoked consent and preserve the previous completed inventory.

## First deliverable and decision

Build a read-only Drive experiment against one selected folder after user authorization. Test paginated responses, repeated names, shortcuts, absent checksums, revoked access and interrupted sync with fixtures first. Assert that the client issues only metadata requests.

Report the number of items observed, checksum coverage, exact Amazon hash matches, additional renamed matches, ambiguous candidates, API requests and elapsed time. Compare the same folder against the mounted metadata workflow. If checksums are sparse, use the measured gain in capture dates, dimensions and stable IDs to decide whether maintaining OAuth is worthwhile. Prioritize the Mac manifest next if it fills more gaps in iCloud discovery.
