"""A trip vault original can substantiate several itinerary items without copying the file."""

from collections import defaultdict


def validate_items(db, project_id, item_ids):
    ids = list(dict.fromkeys(item_ids))
    if any(type(i) is not int or i < 1 for i in ids):
        raise ValueError("invalid trip item id")
    if ids:
        marks = ",".join("?" for _ in ids)
        count = db.execute(f"SELECT COUNT(*) FROM trip_items WHERE project_id=? AND id IN ({marks})",
                           (project_id, *ids)).fetchone()[0]
        if count != len(ids):
            raise ValueError("trip item does not belong to this trip")
    return ids


def item_ids(db, project_id, doc_id):
    return [r[0] for r in db.execute(
        "SELECT l.trip_item_id FROM trip_document_items l JOIN trip_documents d ON d.id=l.document_id "
        "WHERE l.project_id=? AND d.project_id=l.project_id AND l.document_id=? "
        "ORDER BY l.trip_item_id IS NOT d.trip_item_id,l.trip_item_id", (project_id, doc_id))]


def _write(db, project_id, doc_id, item_list, *, replace):
    doc = db.execute("SELECT trip_item_id FROM trip_documents WHERE id=? AND project_id=?",
                     (doc_id, project_id)).fetchone()
    if not doc:
        raise ValueError("document does not belong to this trip")
    ids = validate_items(db, project_id, item_list)
    if replace:
        db.execute("DELETE FROM trip_document_items WHERE document_id=? AND project_id=?", (doc_id, project_id))
    db.executemany("INSERT OR IGNORE INTO trip_document_items(project_id,document_id,trip_item_id) VALUES(?,?,?)",
                   ((project_id, doc_id, iid) for iid in ids))
    if replace or (doc[0] is None and ids):
        db.execute("UPDATE trip_documents SET trip_item_id=? WHERE id=?", (ids[0] if ids else None, doc_id))
    return item_ids(db, project_id, doc_id)


def append_items(db, project_id, doc_id, item_ids):
    return _write(db, project_id, doc_id, item_ids, replace=False)


def replace_items(db, project_id, doc_id, item_ids):
    return _write(db, project_id, doc_id, item_ids, replace=True)


def remap_item(db, source_item_id, target_item_id):
    """Merge transaction only. Redirect provenance before removing a duplicate segment."""
    if source_item_id == target_item_id:
        return
    target = db.execute("SELECT project_id FROM trip_items WHERE id=?", (target_item_id,)).fetchone()
    if not target:
        raise ValueError("target trip item is missing")
    db.execute("INSERT OR IGNORE INTO trip_document_items(project_id,document_id,trip_item_id) "
               "SELECT ?,document_id,? FROM trip_document_items WHERE trip_item_id=?",
               (target[0], target_item_id, source_item_id))
    db.execute("DELETE FROM trip_document_items WHERE trip_item_id=?", (source_item_id,))
    db.execute("UPDATE trip_documents SET trip_item_id=? WHERE trip_item_id=?", (target_item_id, source_item_id))


def move_project(db, source_pid, target_pid):
    """Finalize a merge after moving the retained documents and items in the same transaction."""
    db.execute("UPDATE trip_document_items SET project_id=? WHERE project_id=?", (target_pid, source_pid))


def by_document(db, project_id, viewer_uid=None, *, doc_id=None):
    """A private checklist item id must not escape through shared document metadata."""
    result = defaultdict(list)
    for row in db.execute(
        "SELECT l.document_id,l.trip_item_id FROM trip_document_items l "
        "JOIN trip_documents d ON d.id=l.document_id AND d.project_id=l.project_id "
        "JOIN trip_items i ON i.id=l.trip_item_id AND i.project_id=l.project_id JOIN projects p ON p.id=l.project_id "
        "WHERE l.project_id=? AND (? IS NULL OR d.id=?) AND (d.visibility='shared' OR d.uploader_user_id=?) "
        "AND (i.kind!='checklist' OR (? IS NOT NULL AND (i.packing_scope='shared' OR COALESCE(i.packing_user_id,p.owner_id)=?))) "
        "ORDER BY l.document_id,l.trip_item_id IS NOT d.trip_item_id,l.trip_item_id",
        (project_id, doc_id, doc_id, viewer_uid, viewer_uid, viewer_uid),
    ):
        result[row[0]].append(row[1])
    return result


def visible_item_ids(db, project_id, doc_id, viewer_uid):
    return by_document(db, project_id, viewer_uid, doc_id=doc_id)[doc_id]


def visible_by_item(db, uid, project_ids):
    ids = list(dict.fromkeys(project_ids))
    if not ids or uid is None:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        "SELECT l.trip_item_id,d.id,d.title,d.ext,d.mime_type,l.project_id FROM trip_document_items l "
        "JOIN trip_documents d ON d.id=l.document_id AND d.project_id=l.project_id "
        "JOIN trip_items i ON i.id=l.trip_item_id AND i.project_id=l.project_id "
        "JOIN projects p ON p.id=l.project_id JOIN project_members m ON m.project_id=l.project_id "
        f"WHERE m.user_id=? AND l.project_id IN ({marks}) AND (d.visibility='shared' OR d.uploader_user_id=?) "
        "AND (i.kind!='checklist' OR i.packing_scope='shared' OR COALESCE(i.packing_user_id,p.owner_id)=?) "
        "ORDER BY d.created_at DESC,d.id DESC", (uid, *ids, uid, uid),
    )
    result = defaultdict(list)
    for r in rows:
        doc = {key: r[key] for key in ("id", "title", "ext", "mime_type")}
        doc["file_url"] = f"/api/trips/{r['project_id']}/documents/{r['id']}/file"
        result[r["trip_item_id"]].append(doc)
    return dict(result)


def document_ids_for_item(db, project_id, item_id):
    """Internal trash snapshots only. Includes private documents."""
    return [r[0] for r in db.execute(
        "SELECT document_id FROM trip_document_items WHERE project_id=? AND trip_item_id=? ORDER BY document_id",
        (project_id, item_id))]


def backfill_chat_links(db, project_id, *, uid=None, apply=False, verified_dates=None):
    """Operator-only bounded scan. verified_dates maps a document id to departure dates read from its original."""
    from .trip_link_recovery import review_links

    return review_links(db, project_id, uid=uid, apply=apply, verified_dates=verified_dates or {})
