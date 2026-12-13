import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.embeddings import get_embedder
from app.models import Chunk, Collection, Document


def chunk_text(text: str, size: int = 800, overlap: int = 120) -> list[str]:
    """Greedy word-boundary windows of about `size` characters, each starting `overlap` characters before the previous end."""
    words = re.findall(r"\S+", text)
    chunks, cur = [], []
    n = 0
    for w in words:
        if n + len(w) + 1 > size and cur:
            chunks.append(" ".join(cur))
            tail, k = [], 0
            for x in reversed(cur):
                if k + len(x) + 1 > overlap:
                    break
                tail.insert(0, x)
                k += len(x) + 1
            cur, n = tail, k
        cur.append(w)
        n += len(w) + 1
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def ingest(db: Session, collection: Collection, title: str, text: str) -> tuple[Document, int]:
    parts = chunk_text(text)
    vectors = get_embedder().embed(parts)
    doc = Document(collection_id=collection.id, title=title, char_count=len(text))
    db.add(doc)
    db.flush()
    db.add_all(Chunk(document_id=doc.id, idx=i, text=t, embedding=v) for i, (t, v) in enumerate(zip(parts, vectors, strict=True)))
    db.commit()
    return doc, len(parts)


def search(db: Session, collection_names: list[str], query: str, k: int = 4) -> list[dict]:
    """Cosine-distance search in pgvector, limited to the given collections. Every hit carries document_id and chunk_id for citation."""
    if not collection_names:
        return []
    qv = get_embedder().embed([query])[0]
    dist = Chunk.embedding.cosine_distance(qv)
    rows = db.execute(
        select(Chunk, Document, Collection.name, dist.label("d"))
        .join(Document, Document.id == Chunk.document_id)
        .join(Collection, Collection.id == Document.collection_id)
        .where(Collection.name.in_(collection_names))
        .order_by(dist)
        .limit(k)
    ).all()
    return [
        {"document_id": d.id, "chunk_id": c.id, "chunk_index": c.idx, "document_title": d.title, "collection": cname, "score": round(1 - float(dd), 4), "text": c.text}
        for c, d, cname, dd in rows
    ]
