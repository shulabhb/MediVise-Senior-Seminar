from typing import List, Optional
import logging
from sqlalchemy.orm import Session
from .models import DocumentChunk
from .schemas_summary import DocumentSnippet
from .embedding_service import embed_text
import time

logger = logging.getLogger(__name__)

def expand_medical_query(query: str) -> str:
    """
    Expand common medical abbreviations in the query to improve semantic matching.
    """
    if not query:
        return ""
        
    # Common medical abbreviations map
    MEDICAL_ABBREVIATIONS = {
        "bp": "blood pressure",
        "hr": "heart rate",
        "a1c": "hemoglobin a1c glycated",
        "cbc": "complete blood count",
        "cmp": "comprehensive metabolic panel",
        "bmp": "basic metabolic panel",
        "lipid": "lipid panel cholesterol",
        "ts": "thyroid stimulating hormone",
        "tsh": "thyroid stimulating hormone",
        "cxr": "chest x-ray",
        "mri": "magnetic resonance imaging",
        "ct": "computed tomography",
        "ekg": "electrocardiogram",
        "ecg": "electrocardiogram",
        "rx": "prescription",
        "dx": "diagnosis",
        "hx": "history",
        "sx": "symptoms",
        "tx": "treatment",
        "uti": "urinary tract infection",
        "uri": "upper respiratory infection",
        "copd": "chronic obstructive pulmonary disease",
        "dm": "diabetes mellitus",
        "htn": "hypertension",
        "cad": "coronary artery disease",
        "chf": "congestive heart failure",
        "mg": "milligrams",
        "bid": "twice a day",
        "tid": "three times a day",
        "qid": "four times a day",
        "prn": "as needed",
        "po": "by mouth",
    }
    
    words = query.lower().split()
    expanded_words = []
    
    for word in words:
        # Strip punctuation
        clean_word = word.strip(".,!?:;()")
        if clean_word in MEDICAL_ABBREVIATIONS:
            expanded_words.append(f"{word} ({MEDICAL_ABBREVIATIONS[clean_word]})")
        else:
            expanded_words.append(word)
            
    return " ".join(expanded_words)

def cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
    """
    Compute cosine similarity between two vectors.
    """
    if not vec1 or not vec2 or len(vec1) != len(vec2):
        return 0.0
        
    dot = sum(a * b for a, b in zip(vec1, vec2))
    norm1 = sum(a * a for a in vec1) ** 0.5
    norm2 = sum(b * b for b in vec2) ** 0.5
    
    if norm1 == 0 or norm2 == 0:
        return 0.0
        
    return dot / (norm1 * norm2)

async def semantic_retrieve_snippets(
    db: Session,
    user_id: str,
    query: str,
    document_id: Optional[int] = None,
    top_k: int = 8,
) -> List[DocumentSnippet]:
    """
    Retrieve snippets using semantic search over DocumentChunks.
    """
    if not query or not query.strip():
        return []
        
    try:
        start_time = time.time()
        
        # 1. Expand query
        expanded_query = expand_medical_query(query)
        
        # 2. Embed query
        query_embedding = await embed_text(expanded_query)
        if not query_embedding:
            logger.warning(f"Failed to embed query: {expanded_query}")
            return []
            
        # 3. Fetch chunks
        # Naive approach: fetch all, then sort. 
        query_obj = db.query(DocumentChunk).filter(DocumentChunk.user_id == user_id)
        if document_id:
            query_obj = query_obj.filter(DocumentChunk.document_id == document_id)
            
        chunks = query_obj.all()
        
        if not chunks:
            return []
            
        # 4. Compute similarities
        scored_chunks = []
        for chunk in chunks:
            if not chunk.embedding:
                continue
            
            # chunk.embedding is stored as JSON, SQLAlchemy loads it as list
            score = cosine_similarity(query_embedding, chunk.embedding)
            scored_chunks.append((score, chunk))
            
        # 5. Sort and take top_k
        scored_chunks.sort(key=lambda x: x[0], reverse=True)
        top_chunks = scored_chunks[:top_k]
        
        results = []
        for score, chunk in top_chunks:
            snippet = DocumentSnippet(
                text=chunk.chunk_text,
                citation=f"doc:{chunk.document_id} chunk:{chunk.order_index}",
                relevance_score=score
            )
            results.append(snippet)
            
        duration = (time.time() - start_time) * 1000
        logger.info(f"Semantic search retrieved {len(results)} snippets in {duration:.0f}ms for query: '{query}' (expanded: '{expanded_query}')")
        
        return results
        
    except Exception as e:
        logger.error(f"Error in semantic_retrieve_snippets: {e}")
        return []

