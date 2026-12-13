from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rag
from app.db import get_db
from app.deps import ANY, OPERATE, require
from app.models import Collection, Document, User
from app.schemas import CollectionIn, CollectionOut, DocumentIn, DocumentOut

router = APIRouter(prefix="/api/collections")


def _col(db: Session, cid: int) -> Collection:
    c = db.get(Collection, cid)
    if c is None:
        raise HTTPException(404, "collection not found")
    return c


@router.post("", response_model=CollectionOut, status_code=201)
def create(body: CollectionIn, db: Session = Depends(get_db), _: User = Depends(require(*OPERATE))):
    c = Collection(name=body.name)
    db.add(c)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "collection name already exists") from None
    return c


@router.get("", response_model=list[CollectionOut])
def list_(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(Collection).order_by(Collection.id)).all()


@router.post("/{cid}/documents", status_code=201)
def add_document(cid: int, body: DocumentIn, db: Session = Depends(get_db), _: User = Depends(require(*OPERATE))):
    doc, n = rag.ingest(db, _col(db, cid), body.title, body.text)
    return {"document": DocumentOut.model_validate(doc, from_attributes=True), "chunks": n}


@router.get("/{cid}/documents", response_model=list[DocumentOut])
def documents(cid: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    _col(db, cid)
    return db.scalars(select(Document).where(Document.collection_id == cid).order_by(Document.id)).all()


@router.get("/{cid}/search")
def search(cid: int, q: str = Query(min_length=1, max_length=1000), k: int = Query(4, ge=1, le=10), db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return rag.search(db, [_col(db, cid).name], q, k)
