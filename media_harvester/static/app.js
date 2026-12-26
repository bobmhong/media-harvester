"use strict";
const $ = selector => document.querySelector(selector);
const make = (tag, text, css) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (css) el.className = css;
  return el;
};
const count = n => n.toLocaleString();
function bytes(n) {
  if (!n) return "0 B";
  const i = Math.max(0, Math.min(4, Math.floor(Math.log(n) / Math.log(1024))));
  return (n / (1024 ** i)).toFixed(i ? 1 : 0) + " " + ["B","KiB","MiB","GiB","TiB"][i];
}
const views = {
  all: ["All assets", "assets", "Each unique file appears once. Select an item to see its locations."],
  duplicates: ["Exact copies", "duplicates", "Identical contents found at multiple paths. Some may be intentional backups."],
  single: ["One source", "single", "Only one scanned source holds these files, even if it contains several copies."],
  similar: ["Possible matches", null, "Different contents with similar images or filenames. Review each pair before drawing conclusions."],
  "cloud-matches": ["Cloud matches", null, "Cloud records and local files with matching names. Even equal sizes do not verify a backup."],
  remote: ["Cloud only", "remote", "Sync placeholders and Photos originals reported in iCloud without local bytes. Excluded from copy counts."],
  inventory: ["Sync inventory", null, "Mac Photos records and folder placeholders, including unavailable and referenced originals."],
  missing: ["Missing", null, "No locations still present at the last scan. A file may have moved or become cloud only."]
};
let view = "all", source = "", page = 0, stats, generation = 0, scanning;
async function get(url) {
  const response = await fetch(url);
  if (!response.ok) throw Error("Catalog unavailable. Check that the server is running and refresh.");
  return response.json();
}
function navButton(label, total, active, click) {
  const button = make("button");
  button.append(make("span", label));
  if (total !== undefined) button.append(make("small", count(total)));
  button.setAttribute("aria-pressed", active);
  button.onclick = click;
  return button;
}
function navigation() {
  $("#views").replaceChildren(...Object.entries(views).map(([key, [name, metric]]) =>
    navButton(name, stats[metric], view === key, () => { view = key; load(); })));
  const sources = [navButton("All sources", stats.sources.length, !source, () => {source = ""; load();})];
  for (const s of stats.sources) {
    const b = navButton(s.name, undefined, source === s.name, () => {source = s.name; load();});
    b.append(make("em", count(s.files) + " local · " + count(s.remote) + " cloud only"));
    b.append(make("em", (!s.online ? "Offline" : scanning === s.name ? "Scanning" : s.errors || !s.finished ? "Incomplete" : "Connected") +
      " · " + (s.last_complete ? new Date(s.last_complete).toLocaleDateString() : "No full scan")));
    b.title = s.root;
    sources.push(b);
  }
  $("#sources").replaceChildren(...sources);
  $("#title").textContent = views[view][0] + (source ? " / " + source : "");
  $("#description").textContent = views[view][2];
  const warnings = [];
  if (stats.sources.some(s => s.name !== scanning && (s.errors || !s.finished))) warnings.push("A scan is incomplete. Counts include earlier observations.");
  if (stats.sources.some(s => !s.online)) warnings.push("Offline sources show their last scanned contents.");
  if (!stats.images) warnings.push("Install image support to see previews.");
  $("#warning").textContent = warnings.join(" ");
}
function picture(item) {
  const box = make("div", "", "picture");
  const fallback = make("span", item.status ? item.status : item.kind, "type");
  box.append(fallback);
  if (stats.images && item.kind === "image" && item.copies && item.dhash) {
    const img = make("img");
    img.alt = "";
    img.loading = "lazy";
    img.onload = () => fallback.remove();
    img.onerror = () => { img.remove(); fallback.textContent = "Preview unavailable"; };
    img.src = "/preview/" + item.id;
    box.append(img);
  }
  return box;
}
function filename(item) { return item.filename || item.locations[0].filename; }
function card(item) {
  const button = make("button", "", "card");
  const caption = make("div", "", "caption");
  const name = filename(item);
  caption.append(make("strong", name), make("span", item.status ? item.source + " · " + item.kind :
    bytes(item.size) + " · " + item.copies + (item.copies === 1 ? " copy" : " copies")));
  button.title = name;
  button.append(picture(item), caption);
  button.onclick = () => details(item);
  return button;
}
function result(item) {
  if (!item.left) return card(item);
  const pair = make("section", "", "pair");
  pair.append(make("strong", item.reasons.join(" + ")), card(item.left), card(item.right));
  return pair;
}
function details(item) {
  const d = $("#detail");
  d.replaceChildren(picture(item));
  const h = make("h2", filename(item));
  h.id = "file";
  d.append(h);
  function field(key, value) {
    if (value == null || String(value) === "") return;
    d.append(make("small", key), make("p", Array.isArray(value) ? value.join(", ") : String(value)));
  }
  function metadata(meta) {
    for (const [k,v] of Object.entries(meta)) {
      if (k === "mtime_ns") field("Modified", new Date(v/1e6).toLocaleString());
      else field(k, k === "size" && v ? bytes(v) : v);
    }
  }
  if (item.status) {
    field("Source", item.source);
    field("Status", item.status);
    if (item.status !== "placeholder") field("Photos UUID", item.uuid);
    metadata(item.metadata);
  } else {
    field("Media", [item.format || item.kind, bytes(item.size), item.width && item.width+" × "+item.height,
                    item.duration && item.duration.toFixed(1)+" seconds"].filter(Boolean).join(" · "));
    field("Captured", item.captured);
    field("Tags", item.tags);
    field("SHA-256", item.sha256);
    d.append(make("h3", "Locations"));
    for (const loc of item.locations) {
      const separator = loc.root.includes("\\") ? "\\" : "/";
      field(loc.source + (loc.present ? "" : " · missing"), loc.root + (loc.root.endsWith(separator) ? "" : separator) + loc.path);
      field("Observed", new Date(loc.observed).toLocaleString());
      for (const photo of loc.photos) metadata(photo);
    }
  }
  $("dialog").showModal();
  $("dialog").scrollTop = 0;
}
async function load(target = 0, refresh = false) {
  const token = ++generation;
  page = target;
  $("#grid").textContent = "Loading…";
  $(".pages").hidden = true;
  try {
    if (refresh || !stats) stats = await get("/api/stats");
    if (token === 1 && !stats.assets && stats.remote) view = "remote";
    if (token !== generation) return;
    navigation();
    const params = new URLSearchParams({view, source, page, kind:$("#kind").value, q:$("#search").value});
    const data = await get("/api/items?" + params);
    if (token !== generation) return;
    $("#grid").className = ["similar","cloud-matches"].includes(view) ? "pairs" : "";
    $("#grid").replaceChildren(...data.items.map(result));
    if (!data.items.length) $("#grid").append(make("p", "No items in this view. Try another source or filter."));
    $(".pages").hidden = !(page || data.more);
    $("#page").textContent = "Page " + (page+1);
    $("#next").disabled = !data.more;
    $("#prev").disabled = !page;
  } catch (error) {
    if (token === generation) $("#grid").textContent = error.message;
  }
}
let timer;
$("#search").oninput = () => { clearTimeout(timer); timer = setTimeout(() => load(), 250); };
$("#kind").onchange = () => load();
$("#refresh").onclick = () => { load(0,true); pollScan(); };
$("#prev").onclick = () => { load(page-1); window.scrollTo(0,0); };
$("#next").onclick = () => { load(page+1); window.scrollTo(0,0); };
load();

function seconds(n) {
  if (n == null) return "unknown";
  if (n < 60) return Math.ceil(n) + "s";
  return Math.floor(n / 60) + "m " + Math.floor(n % 60) + "s";
}
let lastScan, pollTimer, pollGeneration = 0;
function displayScan(s) {
  const box = $("#scan");
  box.hidden = !s;
  if (!s) return;
  const running = s.state === "running";
  const wasRunning = scanning;
  scanning = running ? s.source : undefined;
  if (stats && (wasRunning !== scanning || (lastScan && lastScan !== s.scan_id))) {
    if (wasRunning || lastScan !== undefined) load(page, true);
    else navigation();
  }
  if (s.scan_id !== lastScan) box.open = running;
  lastScan = s.scan_id;
  const total = s.total == null ? "" : " / " + count(s.total);
  const summary = [s.source + " · " + s.state, count(s.processed) + total + " items"];
  if (s.items_per_minute != null) summary.push(count(Math.round(s.items_per_minute)) + "/min");
  if (running) summary.push("ETA " + seconds(s.eta_seconds));
  $("#scan-summary").textContent = summary.join("   ·   ");
  const bar = $("#scan-progress");
  bar.hidden = !running;
  if (s.total && s.total >= s.processed) {
    bar.max = s.total;
    bar.value = s.processed;
  } else bar.removeAttribute("value");
  const current = [s.stage, s.current_file];
  if (s.elapsed_seconds != null) current.push(seconds(s.elapsed_seconds) + " elapsed");
  if (s.time) current.push("Updated " + new Date(s.time).toLocaleTimeString());
  $("#scan-current").textContent = current.filter(Boolean).join(" · ");
  const c = s.counts;
  const details = c
    ? [count(s.committed) + " committed", count(c.hashed) + " files hashed", count(c.reused) + " reused",
       count(c.placeholders + c.cloud_only) + " remote", bytes(s.bytes_hashed) + " hashed",
       bytes(s.bytes_per_second) + "/s", count(c.errors) + " errors"]
    : ["Saved checkpoints only", count(s.local_files) + " local", count(s.remote) + " remote",
       bytes(s.local_bytes) + " cataloged", s.errors == null ? "" : count(s.errors) + " errors"];
  $("#scan-counts").textContent = details.filter(Boolean).join(" · ");
  const stages = Object.entries(s.stage_seconds || {}).sort((a,b) => b[1]-a[1]);
  $("#scan-stages").replaceChildren(...stages.map(([key, value]) =>
    make("span", key.replace("_"," ") + " " + value.toFixed(2) + "s")));
}
async function pollScan() {
  clearTimeout(pollTimer);
  const token = ++pollGeneration;
  try {
    const s = await get("/api/status");
    if (token !== pollGeneration) return;
    displayScan(s);
  } catch {
    if (token === pollGeneration) $("#scan").hidden = true;
  } finally {
    if (token === pollGeneration) pollTimer = setTimeout(pollScan, 5000);
  }
}
pollScan();
