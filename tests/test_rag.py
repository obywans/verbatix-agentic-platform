import pytest

from app import rag
from app.db import SessionLocal
from app.models import Chunk, Collection
from tests.conftest import events, new_agent, run_agent

DOCS = {
    "Invoice policy": "Invoices above 5000 EUR need a second signature from the finance director. Payment terms are 30 days net. Late payments accrue interest of 2 percent per month.",
    "Travel policy": "Employees book flights through the travel desk. Economy class is mandatory for flights shorter than six hours. Hotel stays are capped at 180 EUR per night.",
    "Security policy": "All laptops use full disk encryption. Passwords are rotated every 90 days. Report phishing emails to the security team immediately.",
}


def _seed(client, headers, name="policies"):
    cid = client.post("/api/collections", json={"name": name}, headers=headers).json()["id"]
    ids = {}
    for title, text in DOCS.items():
        r = client.post(f"/api/collections/{cid}/documents", json={"title": title, "text": text}, headers=headers)
        assert r.status_code == 201 and r.json()["chunks"] >= 1
        ids[title] = r.json()["document"]["id"]
    return cid, ids


def test_chunking_overlap_and_bounds():
    text = " ".join(f"word{i}" for i in range(600))
    chunks = rag.chunk_text(text, size=800, overlap=120)
    assert len(chunks) > 3 and all(len(c) <= 800 for c in chunks)
    assert set(chunks[0].split()[-3:]) & set(chunks[1].split()[:20])  # overlap present
    assert rag.chunk_text("") == [] and rag.chunk_text("short") == ["short"]


def test_embeddings_stored_in_pgvector_and_search_ranks_semantically(client, operator, viewer):
    cid, ids = _seed(client, operator)
    with SessionLocal() as db:
        assert db.query(Chunk).count() == 3 and len(db.query(Chunk).first().embedding) == 384
    hits = client.get(f"/api/collections/{cid}/search", params={"q": "how often must employees change their password?"}, headers=viewer).json()
    assert hits[0]["document_id"] == ids["Security policy"] and hits[0]["chunk_id"] and hits[0]["chunk_index"] == 0
    hits = client.get(f"/api/collections/{cid}/search", params={"q": "maximum hotel price per night"}, headers=viewer).json()
    assert hits[0]["document_title"] == "Travel policy"
    assert hits[0]["score"] > hits[-1]["score"]


def test_search_is_scoped_to_collections(client, operator):
    _seed(client, operator, "policies")
    other = client.post("/api/collections", json={"name": "other"}, headers=operator).json()["id"]
    client.post(f"/api/collections/{other}/documents", json={"title": "Cooking", "text": "Boil the pasta for nine minutes in salted water."}, headers=operator)
    with SessionLocal() as db:
        assert {h["collection"] for h in rag.search(db, ["other"], "pasta", 5)} == {"other"}
        assert rag.search(db, [], "pasta") == []
        assert db.query(Collection).count() == 2


def test_agent_doc_search_returns_citations(client, operator):
    _, ids = _seed(client, operator)
    a = new_agent(client, operator, tools=["doc_search"], collections=["policies"])
    run = run_agent(client, operator, a["id"], 'CALL doc_search {"query": "invoice second signature", "top_k": 2}')
    assert run["status"] == "succeeded"
    out = [e for e in events(client, operator, run["id"]) if e["type"] == "tool_call"][0]["output"]
    assert f'"document_id": {ids["Invoice policy"]}' in out and '"chunk_id"' in out


def test_collection_errors(client, operator, viewer):
    assert client.post("/api/collections", json={"name": "c"}, headers=viewer).status_code == 403
    assert client.post("/api/collections/99/documents", json={"title": "t", "text": "x"}, headers=operator).status_code == 404
    client.post("/api/collections", json={"name": "c"}, headers=operator)
    assert client.post("/api/collections", json={"name": "c"}, headers=operator).status_code == 409
    assert client.post("/api/collections/1/documents", json={"title": "t", "text": ""}, headers=operator).status_code == 422


@pytest.mark.parametrize("k", [0, 11])
def test_search_k_validation(client, operator, k):
    cid = client.post("/api/collections", json={"name": "c"}, headers=operator).json()["id"]
    assert client.get(f"/api/collections/{cid}/search", params={"q": "x", "k": k}, headers=operator).status_code == 422
