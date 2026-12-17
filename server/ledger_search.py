"""Read-only command palette lookup for rows outside the member's state preview."""

from heapq import nlargest

from .ledger import MEMBER_ROLE_SQL

PAGE_SIZE = 48


def _rank(row, needle):
    # Match the palette's literal Unicode search. SQLite's lower() is ASCII-only.
    titles = (row["title_zh"].lower(), row["title_en"].lower())
    if needle == f"#{row['id']}" or needle in titles:
        return 0
    if any(t.startswith(needle) for t in titles):
        return 1
    if any(needle in t for t in titles):
        return 2
    if needle in row["note"].lower():
        return 3
    return None


def _matches(db, uid, skip, needle, before):
    # Resolve access again for every page, including trip membership. Walk each
    # member book using its date/id index. Don't hydrate splits, FX or balances.
    books = db.execute(f"SELECT l.id FROM ledgers l WHERE ({MEMBER_ROLE_SQL}) IS NOT NULL", {"uid": uid})
    for book in books:
        rows = db.execute(
            "SELECT * FROM (SELECT id,ledger_id,title_zh,title_en,spent_date,note,stage,allocation_pending "
            "FROM ledger_entries WHERE ledger_id=? ORDER BY spent_date DESC,id DESC LIMIT -1 OFFSET ?) "
            "WHERE stage='posted' AND allocation_pending=0",
            (book["id"], skip),
        )
        for row in rows:
            rank = _rank(row, needle)
            if rank is None:
                continue
            order = (-rank, row["spent_date"], row["id"])
            if before is None or order < before:
                yield order, {
                    "id": row["id"], "ledger_id": row["ledger_id"], "rank": rank,
                    "spent_date": row["spent_date"], "title": {"zh": row["title_zh"], "en": row["title_en"]},
                }


def search(db, uid, preview, query, cursor):
    before = (-cursor.rank, cursor.spent_date, cursor.id) if cursor else None
    rows = nlargest(PAGE_SIZE + 1, _matches(db, uid, preview, query.lower(), before), key=lambda pair: pair[0])
    items = [item for _, item in rows[:PAGE_SIZE]]
    after = {k: items[-1][k] for k in ("rank", "spent_date", "id")} if len(rows) > PAGE_SIZE else None
    return {"items": items, "next": after}
