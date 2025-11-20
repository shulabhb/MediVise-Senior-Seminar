"""
Medication Search API using RxNorm
Provides autocomplete suggestions for medication names
"""
import httpx
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy import Column, String, Integer, DateTime, func
from typing import List, Dict, Any
import logging
from datetime import datetime, timedelta

from app.database import get_db, Base
from app.auth import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/medications", tags=["medication-search"])

RXNORM_BASE = "https://rxnav.nlm.nih.gov/REST"

# ============================================================================
# CACHE MODEL
# ============================================================================

class MedicationCache(Base):
    """Cache for RxNorm medication lookups to reduce API calls"""
    __tablename__ = "medication_cache"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    rxcui = Column(String(64), unique=True, index=True)
    name = Column(String(256), index=True)
    synonym = Column(String(256), nullable=True)
    tty = Column(String(32), nullable=True)  # Term type (SBD, SCD, IN, etc.)
    popularity_score = Column(Integer, default=0)  # Track usage
    last_seen = Column(DateTime, default=func.now(), onupdate=func.now())
    created_at = Column(DateTime, default=func.now())


# ============================================================================
# SEARCH ENDPOINT
# ============================================================================

@router.get("/search")
async def search_medications(
    q: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> List[Dict[str, Any]]:
    """
    Search for medications by name using RxNorm API with local caching.
    
    Args:
        q: Search query (minimum 2 characters)
        
    Returns:
        List of medication suggestions with rxcui, name, synonym, tty
        
    Example:
        GET /api/medications/search?q=lipi
        Returns: [
            {"rxcui": "153165", "name": "Lipitor", "synonym": "Atorvastatin", "tty": "BN"},
            ...
        ]
    """
    # Validate query length
    if len(q.strip()) < 2:
        return []
    
    query = q.strip().lower()
    
    # ========================================================================
    # STEP 1: Check local cache first (fast path)
    # ========================================================================
    try:
        cached_results = (
            db.query(MedicationCache)
            .filter(MedicationCache.name.ilike(f"{query}%"))
            .order_by(MedicationCache.popularity_score.desc())
            .limit(15)
            .all()
        )
        
        if cached_results:
            logger.info(f"Cache hit for query '{query}' - {len(cached_results)} results")
            
            # Update popularity scores
            for med in cached_results:
                med.popularity_score += 1
                med.last_seen = datetime.utcnow()
            db.commit()
            
            return [
                {
                    "rxcui": med.rxcui,
                    "name": med.name,
                    "synonym": med.synonym,
                    "tty": med.tty,
                }
                for med in cached_results
            ]
    except Exception as e:
        logger.warning(f"Cache lookup failed: {e}")
        # Continue to API call
    
    # ========================================================================
    # STEP 2: Call RxNorm API (cache miss)
    # ========================================================================
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # Use approximateTerm for fuzzy matching
            logger.info(f"Calling RxNorm API for query '{query}'")
            r = await client.get(
                f"{RXNORM_BASE}/approximateTerm.json",
                params={"term": query, "maxEntries": 20},
            )
            r.raise_for_status()
            
            data = r.json()
            
            # Parse candidates
            candidates = (
                data.get("approximateGroup", {})
                .get("candidate", [])
            )
            
            if not candidates:
                logger.info(f"No RxNorm results for query '{query}'")
                return []
            
            results = []
            
            # Fetch detailed properties for each candidate
            for c in candidates[:15]:  # Limit to 15 to avoid too many API calls
                rxcui = c.get("rxcui")
                if not rxcui:
                    continue
                
                try:
                    r2 = await client.get(
                        f"{RXNORM_BASE}/rxcui/{rxcui}/properties.json",
                        timeout=3.0
                    )
                    
                    if r2.status_code != 200:
                        continue
                    
                    props = r2.json().get("properties", {})
                    name = props.get("name")
                    synonym = props.get("synonym")
                    tty = props.get("tty")
                    
                    if not name:
                        continue
                    
                    # Cache this result
                    try:
                        existing = db.query(MedicationCache).filter(
                            MedicationCache.rxcui == rxcui
                        ).first()
                        
                        if existing:
                            # Update existing
                            existing.name = name
                            existing.synonym = synonym
                            existing.tty = tty
                            existing.popularity_score += 1
                            existing.last_seen = datetime.utcnow()
                        else:
                            # Create new
                            new_med = MedicationCache(
                                rxcui=rxcui,
                                name=name,
                                synonym=synonym,
                                tty=tty,
                                popularity_score=1,
                            )
                            db.add(new_med)
                        
                        db.commit()
                    except Exception as cache_error:
                        logger.warning(f"Failed to cache medication {rxcui}: {cache_error}")
                        db.rollback()
                    
                    results.append({
                        "rxcui": rxcui,
                        "name": name,
                        "synonym": synonym,
                        "tty": tty,
                    })
                    
                except Exception as e:
                    logger.warning(f"Failed to fetch properties for rxcui {rxcui}: {e}")
                    continue
            
            # Deduplicate by name (case-insensitive)
            unique_results = {}
            for r in results:
                name_key = r["name"].lower()
                if name_key not in unique_results:
                    unique_results[name_key] = r
            
            final_results = list(unique_results.values())[:15]
            logger.info(f"RxNorm API returned {len(final_results)} results for '{query}'")
            
            return final_results
            
    except httpx.TimeoutException:
        logger.error(f"RxNorm API timeout for query '{query}'")
        raise HTTPException(
            status_code=504,
            detail="Medication search timed out. Please try again."
        )
    except httpx.HTTPStatusError as e:
        logger.error(f"RxNorm API HTTP error: {e}")
        raise HTTPException(
            status_code=502,
            detail="Medication search service unavailable. Please try again later."
        )
    except Exception as e:
        logger.error(f"Unexpected error in medication search: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to search medications. Please try again."
        )


# ============================================================================
# CACHE MANAGEMENT ENDPOINTS (Optional - for admin)
# ============================================================================

@router.get("/cache/stats")
async def get_cache_stats(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Get medication cache statistics"""
    try:
        total_count = db.query(MedicationCache).count()
        popular_meds = (
            db.query(MedicationCache)
            .order_by(MedicationCache.popularity_score.desc())
            .limit(10)
            .all()
        )
        
        return {
            "total_cached": total_count,
            "most_popular": [
                {
                    "name": med.name,
                    "synonym": med.synonym,
                    "searches": med.popularity_score,
                }
                for med in popular_meds
            ]
        }
    except Exception as e:
        logger.error(f"Failed to get cache stats: {e}")
        return {"total_cached": 0, "most_popular": []}


@router.delete("/cache/cleanup")
async def cleanup_old_cache(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    days: int = 90
) -> Dict[str, Any]:
    """
    Clean up cache entries older than specified days with low popularity.
    Only removes entries with popularity_score < 2 (rarely used).
    """
    try:
        cutoff_date = datetime.utcnow() - timedelta(days=days)
        
        deleted = (
            db.query(MedicationCache)
            .filter(
                MedicationCache.last_seen < cutoff_date,
                MedicationCache.popularity_score < 2
            )
            .delete()
        )
        
        db.commit()
        
        logger.info(f"Cleaned up {deleted} old cache entries")
        
        return {
            "deleted_count": deleted,
            "message": f"Removed {deleted} rarely-used medications older than {days} days"
        }
    except Exception as e:
        logger.error(f"Failed to cleanup cache: {e}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Cache cleanup failed")

