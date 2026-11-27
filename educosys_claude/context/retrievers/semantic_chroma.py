import chromadb
from educosys_claude.config import config
from educosys_claude.paths import chroma_persist_dir
from educosys_claude.llm.factory import get_embedder
from educosys_claude.observability.logger import get_logger


logger = get_logger(__name__)


def retrieve(query: str, k: int = 5) -> list[dict]:
  """
  Embed the query and find the k most similar chunks in ChromaDB.
  Returns a list of results with content and metadata.
  """
  chroma_client = chromadb.PersistentClient(path=chroma_persist_dir())
  collection = chroma_client.get_or_create_collection(name=config["chromadb"]["collection_name"])
  count = collection.count()
  if count == 0:
      logger.info("Chroma collection empty — nothing to retrieve")
      return []
  k = min(max(int(k), 1), count)

  logger.info(f"Retrieving top {k} chunks for query: {query}")


  # Use the same embedder as the indexer — model must match or results will be wrong
  embedder = get_embedder()
  query_embedding = embedder.embed_query(query)


  results = collection.query(
      query_embeddings=[query_embedding],
      n_results=k,
      include=["documents", "metadatas", "distances"]
  )
  docs = (results.get("documents") or [[]])[0] or []
  metas = (results.get("metadatas") or [[]])[0] or []
  dists = (results.get("distances") or [[]])[0] or []
  chunks = []
  for doc, meta, dist in zip(docs, metas, dists):
      chunks.append({
          "content": doc,
          "source": meta["source"],
          "name": meta["name"],
          "type": meta["type"],
          "start_line": meta["start_line"],
          "end_line": meta["end_line"],
          "distance": dist,   # lower = more similar
      })
      logger.debug(f"  Retrieved {meta['type']} '{meta['name']}' from {meta['source']} (distance: {dist:.4f})")


  logger.info(f"Retrieved {len(chunks)} chunks")
  return chunks
