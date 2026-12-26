"""Read models shared by the CLI and the local browser."""

import json
from collections import defaultdict
from itertools import islice
from pathlib import Path


def stats(db):
    result = dict(
        db.execute("""
        SELECT count(*) assets, coalesce(sum(copies),0) files,
               coalesce(sum(copies>1),0) duplicates, coalesce(sum(sources=1),0) single,
               coalesce(sum(size),0) bytes, coalesce(sum((copies-1)*size),0) repeat_bytes
        FROM (SELECT a.size, count(*) copies, count(DISTINCT source_id) sources
              FROM locations l JOIN assets a ON l.asset_id=a.id
              WHERE present GROUP BY a.id)""").fetchone()
    )
    result["remote"] = db.execute(
        "SELECT count(*) FROM photos WHERE status IN ('cloud-only','placeholder')"
    ).fetchone()[0]
    result["sources"] = [
        dict(r, online=Path(r["root"]).is_dir())
        for r in db.execute("""
        SELECT s.name, s.type, s.root, s.last_complete, sc.started, sc.finished, sc.errors,
               (SELECT count(*) FROM locations WHERE source_id=s.id AND present) files,
               (SELECT count(*) FROM photos WHERE source_id=s.id AND status IN
                  ('cloud-only','placeholder')) remote
        FROM sources s JOIN scans sc ON sc.id=(SELECT max(id) FROM scans WHERE source_id=s.id)
        ORDER BY s.name""")
    ]
    return result


def detail(db, asset_id):
    asset = dict(db.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone())
    tags = {r[0] for r in db.execute("SELECT tag FROM tags WHERE asset_id=?", (asset_id,))}
    locations = []
    sources = set()
    for row in db.execute(
        """
        SELECT s.name source, s.root, l.path, l.filename, l.present, l.mtime_ns, l.labels,
               sc.started observed, s.id sid
        FROM locations l JOIN sources s ON l.source_id=s.id JOIN scans sc ON sc.id=l.scan_id
        WHERE l.asset_id=? ORDER BY present DESC, s.name, l.path""",
        (asset_id,),
    ):
        loc = dict(row)
        sid = loc.pop("sid")
        loc["labels"] = json.loads(loc["labels"])
        loc["photos"] = []
        if loc["present"]:
            sources.add(loc["source"])
            tags.update(loc["labels"])
            for item in db.execute(
                """
                SELECT f.role,p.uuid,p.metadata FROM photo_files f
                JOIN photos p USING(source_id,uuid) WHERE source_id=? AND path=?""",
                (sid, row["path"]),
            ):
                photo = dict(json.loads(item["metadata"]), uuid=item["uuid"], role=item["role"])
                loc["photos"].append(photo)
                tags.update(photo["keywords"] or [])
                if photo["favorite"]:
                    tags.add("favorite")
        locations.append(loc)
    return dict(
        asset,
        locations=locations,
        tags=sorted(tags),
        source_count=len(sources),
        copies=sum(l["present"] for l in locations),
    )


def asset_ids(db, view="all", q="", source="", kind="", limit=-1, offset=0):
    conditions = {
        "all": "sum(l.present)>0",
        "duplicates": "sum(l.present)>1",
        "single": "count(DISTINCT CASE WHEN l.present THEN l.source_id END)=1",
        "missing": "sum(l.present)=0",
    }
    having = conditions[view]
    if source:
        having += " AND max(s.name=:source AND (l.present OR :view='missing'))"
    if q:
        having += """ AND (max(instr(lower(l.path || ' ' || l.filename || ' ' || l.labels), lower(:q)))
            OR instr(a.sha256,lower(:q)) OR instr(a.captured,:q)
            OR EXISTS(SELECT 1 FROM tags WHERE asset_id=a.id AND instr(lower(tag),lower(:q)))
            OR EXISTS(SELECT 1 FROM locations m JOIN photo_files f USING(source_id,path)
                JOIN photos p USING(source_id,uuid) WHERE m.asset_id=a.id
                AND instr(lower(p.metadata),lower(:q))))"""
    rows = db.execute(
        f"""
        SELECT a.id FROM assets a JOIN locations l ON l.asset_id=a.id
        JOIN sources s ON s.id=l.source_id WHERE (:kind='' OR a.kind=:kind)
        GROUP BY a.id HAVING {having}
        ORDER BY a.id DESC LIMIT :limit OFFSET :offset""",
        {"kind": kind, "source": source, "q": q, "view": view, "limit": limit, "offset": offset},
    )
    return (r[0] for r in rows)


def inventory(db, view, q, source, kind, limit, offset):
    for row in db.execute(
        """
        SELECT s.name source, p.uuid, p.filename, p.kind, p.status, p.metadata
        FROM photos p JOIN sources s ON p.source_id=s.id
        WHERE (:source='' OR s.name=:source) AND (:kind='' OR p.kind=:kind)
          AND (:view='inventory' OR p.status IN ('cloud-only','placeholder'))
          AND instr(lower(p.filename || ' ' || p.metadata || ' ' || p.uuid),lower(:q))
        ORDER BY p.filename,p.uuid LIMIT :limit OFFSET :offset""",
        {"view": view, "source": source, "kind": kind, "q": q, "limit": limit, "offset": offset},
    ):
        yield dict(row, metadata=json.loads(row["metadata"]))


def cloud_matches(db, q, source, kind, limit, offset):
    """A filename or reported size can suggest a connection, never prove one."""
    rows = db.execute(
        """
        SELECT s.name source,p.uuid,p.filename,p.kind,p.status,p.metadata,a.id,a.size
        FROM photos p JOIN sources s ON s.id=p.source_id
        JOIN locations l ON l.stem=p.stem AND l.present
        JOIN sources other ON other.id=l.source_id
        JOIN assets a ON a.id=l.asset_id AND a.kind=p.kind
        WHERE p.status IN ('cloud-only','placeholder') AND length(p.stem)>=3
          AND (:source='' OR s.name=:source OR other.name=:source)
          AND (:kind='' OR p.kind=:kind)
          AND instr(lower(p.filename || ' ' || p.metadata || ' ' || l.path),lower(:q))
        GROUP BY p.source_id,p.uuid,a.id ORDER BY p.source_id,p.uuid,a.id
        LIMIT :limit OFFSET :offset""",
        {"source": source, "kind": kind, "q": q, "limit": limit, "offset": offset},
    )
    for row in rows:
        record = dict(row, metadata=json.loads(row["metadata"]))
        right = detail(db, record.pop("id"))
        size = record.pop("size")
        reasons = ["filename"]
        if record["metadata"].get("size"):
            reasons.append(
                "same reported size" if size == record["metadata"]["size"] else "different size"
            )
        yield {"left": record, "right": right, "reasons": reasons}


def similar(db, q, source, kind):
    """Index five disjoint bands. At most four changed bits leave one band intact."""
    selected = set(asset_ids(db, q=q, source=source, kind=kind)) if source or q else None
    names, buckets, signatures = defaultdict(list), defaultdict(list), {}
    for row in db.execute(
        """
        SELECT id,kind,width,height,dhash,color FROM assets a WHERE (:kind='' OR kind=:kind)
        AND EXISTS(SELECT 1 FROM locations WHERE asset_id=a.id AND present) ORDER BY id""",
        {"kind": kind},
    ):
        aid = row["id"]
        reasons = defaultdict(list)
        for (stem,) in db.execute(
            "SELECT DISTINCT stem FROM locations WHERE asset_id=? AND present", (aid,)
        ):
            if len(stem) < 3:
                continue
            group = names[row["kind"], stem]
            for other in group:
                reasons[other].append("filename")
            group.append(aid)
        if row["dhash"] is not None:
            value = int(row["dhash"], 16)
            ratio = row["width"] / row["height"]
            rgb = row["color"].to_bytes(3, "big")
            candidates = set()
            for shift in range(0, 64, 13):
                bucket = buckets[shift, (value >> shift) & 8191]
                candidates.update(bucket)
                bucket.append(aid)
            for other in candidates:
                prev, aspect, color = signatures[other]
                distance = (prev ^ value).bit_count()
                if (
                    distance <= 4
                    and abs(ratio / aspect - 1) <= 0.05
                    and max(abs(x - y) for x, y in zip(rgb, color)) <= 24
                ):
                    reasons[other].append(f"visual distance {distance}/64")
            signatures[aid] = value, ratio, rgb
        for other, why in sorted(reasons.items()):
            if selected is None or aid in selected or other in selected:
                yield {"left": detail(db, other), "right": detail(db, aid), "reasons": why}


VIEWS = ("all", "duplicates", "single", "similar", "cloud-matches", "remote", "inventory", "missing")


def listing(db, view="all", q="", source="", kind="", limit=-1, offset=0):
    if view not in VIEWS or offset < 0 or limit < -1:
        raise ValueError("Invalid query")
    if view == "cloud-matches":
        return cloud_matches(db, q, source, kind, limit, offset)
    if view == "similar":
        return islice(similar(db, q, source, kind), offset, offset + limit if limit >= 0 else None)
    if view in ("remote", "inventory"):
        return inventory(db, view, q, source, kind, limit, offset)
    return (detail(db, aid) for aid in asset_ids(db, view, q, source, kind, limit, offset))


def tag(db, prefix, label, remove=False):
    matches = db.execute(
        "SELECT id FROM assets WHERE substr(sha256,1,?)=? LIMIT 2", (len(prefix), prefix.lower())
    ).fetchall()
    if len(matches) != 1 or len(prefix) < 8:
        raise ValueError("Use a unique SHA-256 prefix of at least eight characters")
    if not label.strip():
        raise ValueError("A tag cannot be empty")
    aid = matches[0][0]
    with db:
        if remove:
            db.execute("DELETE FROM tags WHERE asset_id=? AND tag=? AND origin='manual'", (aid, label))
        else:
            db.execute("INSERT OR IGNORE INTO tags VALUES (?,?,'manual')", (aid, label))
    return detail(db, aid)
