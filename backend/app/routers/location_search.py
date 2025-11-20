"""
Location search API with caching and rate limiting
Proxies requests to OpenStreetMap Nominatim API
"""
import httpx
import time
from fastapi import APIRouter, HTTPException, Depends
from typing import List, Dict, Any
from app.auth import get_current_user

router = APIRouter()

# Simple in-memory cache: {query: (timestamp, data)}
LOCATION_CACHE: Dict[str, tuple[float, List[Dict[str, Any]]]] = {}
CACHE_TTL = 3600 * 24  # 24 hours (locations don't change often)

# Rate limiting: {user_id: last_request_time}
RATE_LIMIT: Dict[str, float] = {}
MIN_REQUEST_INTERVAL = 1.0  # 1 second between requests per user

@router.get("/api/location-search")
async def location_search(
    q: str,
    current_user: dict = Depends(get_current_user)
):
    """
    Search for locations using OpenStreetMap Nominatim API
    with caching and rate limiting to be a good API citizen
    """
    user_id = current_user.get("uid")
    q = q.strip()
    
    # Validate query length
    if len(q) < 3:
        return []
    
    # Rate limiting per user
    now = time.time()
    last_request = RATE_LIMIT.get(user_id, 0)
    if now - last_request < MIN_REQUEST_INTERVAL:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait a moment."
        )
    RATE_LIMIT[user_id] = now
    
    # Check cache first
    cache_key = q.lower()
    cached = LOCATION_CACHE.get(cache_key)
    if cached:
        timestamp, data = cached
        if now - timestamp < CACHE_TTL:
            print(f"✅ Cache hit for: {q}")
            return data
    
    # Call Nominatim API
    print(f"🌍 Fetching from Nominatim: {q}")
    url = "https://nominatim.openstreetmap.org/search"
    headers = {
        "User-Agent": "MediVise/1.0 (medical appointment app)"
    }
    params = {
        "q": q,
        "format": "json",
        "addressdetails": "1",
        "limit": "5"
    }
    
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="Location search timed out. Please try again."
        )
    except Exception as e:
        print(f"❌ Nominatim error: {e}")
        raise HTTPException(
            status_code=502,
            detail="Location search temporarily unavailable. You can still type your address manually."
        )
    
    # Handle 503 Service Unavailable
    if response.status_code == 503:
        raise HTTPException(
            status_code=503,
            detail="Location search is temporarily overloaded. Please type your address manually."
        )
    
    # Handle other errors
    if response.status_code != 200:
        raise HTTPException(
            status_code=response.status_code,
            detail=f"Location search failed: {response.status_code}"
        )
    
    # Parse and cache results
    try:
        data = response.json()
        
        # Transform to our format
        results = []
        for item in data:
            results.append({
                "place_id": item.get("place_id"),
                "display_name": item.get("display_name"),
                "lat": item.get("lat"),
                "lon": item.get("lon"),
                "address": item.get("address", {})
            })
        
        # Cache the results
        LOCATION_CACHE[cache_key] = (now, results)
        
        # Limit cache size (keep last 1000 queries)
        if len(LOCATION_CACHE) > 1000:
            # Remove oldest entries
            oldest_keys = sorted(
                LOCATION_CACHE.keys(),
                key=lambda k: LOCATION_CACHE[k][0]
            )[:100]
            for key in oldest_keys:
                del LOCATION_CACHE[key]
        
        print(f"✅ Cached {len(results)} results for: {q}")
        return results
        
    except Exception as e:
        print(f"❌ Error parsing Nominatim response: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to parse location data"
        )

