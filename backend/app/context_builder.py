"""
Smart context builder for LLM conversations.

This module decides what context to include in LLM requests based on:
- Whether the question is medical or casual
- What documents the user has
- What snippets are relevant
"""

from typing import List, Dict, Any, Optional
import logging

logger = logging.getLogger(__name__)

def is_overview_question(user_message: str) -> bool:
    """
    Heuristic: detect broad, summary-style questions like
    'How am I doing overall?' or 'Summarize my health story'.
    """
    if not user_message:
        return False
    
    text = user_message.lower()
    
    # Narrow queries (exclusions) should be checked FIRST
    # Exclude narrow queries even if they contain "summary" (e.g. "summary of this document")
    # or "overall" (e.g. "overall cholesterol")
    narrow_keywords = {" this ", " that ", " document ", " file ", " pdf ", " blood pressure ", " a1c ", " cholesterol ", " weight "}
    
    # Check for narrow context
    # Add space padding to text for word boundary matching or use better regex
    padded_text = f" {text} "
    if any(nk in padded_text for nk in narrow_keywords):
         return False

    # Strong keywords for overview
    overview_keywords = {
        "overview", "overall", "summary", "summarize", "recap", "big picture",
        "health story", "health history", "medical history", "how am i doing",
        "main things", "anything important", "what do you know about me",
        "my profile", "my record", "all my info", "red flags"
    }
    
    if any(kw in text for kw in overview_keywords):
        return True
        
    return False


def build_smart_context(
    user_message: str,
    recent_messages: List[Dict[str, str]],
    is_medical: bool,
    user_has_documents: bool,
    long_term_summary: Optional[str] = None,
    doc_snippets: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Intelligently decide what context to send to the LLM.
    
    Decision logic:
    - Casual questions: Only recent messages (last 5), no docs, no summary
    - Medical questions without docs: Recent messages (last 10) + summary if available
    - Medical questions with docs: Recent messages (last 10) + doc snippets + summary
    
    Args:
        user_message: The current user message
        recent_messages: List of recent conversation messages
        is_medical: Whether this is a medical question (from should_use_memory)
        user_has_documents: Whether user has uploaded any documents
        long_term_summary: Optional long-term medical summary
        doc_snippets: Optional list of relevant document snippets
        
    Returns:
        Dict with:
        - mode: "casual" | "medical"
        - recent_messages: Trimmed list of messages to include
        - doc_snippets: List of snippets or None
        - long_term_summary: Summary text or None
        - context_info: Metadata about what was included
    """
    

    # CASUAL CHAT MODE

    if not is_medical:
        trimmed_recent = recent_messages[-5:] if len(recent_messages) > 5 else recent_messages
        
        logger.info(f"Context mode: CASUAL (using last {len(trimmed_recent)} messages)")
        
        return {
            "mode": "casual",
            "recent_messages": trimmed_recent,
            "doc_snippets": None,
            "long_term_summary": None,
            "context_info": {
                "mode": "casual",
                "message_count": len(trimmed_recent),
                "has_docs": False,
                "has_summary": False,
                "snippet_count": 0,
                "is_overview": False,
            }
        }
    
    # Check for overview question
    is_overview = is_overview_question(user_message)


    # MEDICAL MODE - NO DOCUMENTS
    if not user_has_documents:
        trimmed_recent = recent_messages[-10:] if len(recent_messages) > 10 else recent_messages
        
        logger.info(
            f"Context mode: MEDICAL (no docs) - "
            f"{len(trimmed_recent)} messages, "
            f"summary={'yes' if long_term_summary else 'no'}, "
            f"is_overview={is_overview}"
        )
        
        return {
            "mode": "medical",
            "recent_messages": trimmed_recent,
            "doc_snippets": None,
            "long_term_summary": long_term_summary,
            "context_info": {
                "mode": "medical_no_docs",
                "message_count": len(trimmed_recent),
                "has_docs": False,
                "has_summary": bool(long_term_summary),
                "snippet_count": 0,
                "is_overview": is_overview,
            }
        }
    
    # MEDICAL MODE - WITH DOCUMENTS
    trimmed_recent = recent_messages[-10:] if len(recent_messages) > 10 else recent_messages
    
    # Cap snippets to top 5 and limit total character count
    capped_snippets = None
    if doc_snippets:
        # Take top 5 snippets
        top_snippets = doc_snippets[:5]
        
        # Cap total snippet text to ~2500 chars to avoid context bloat
        total_chars = 0
        capped_snippets = []
        for snippet in top_snippets:
            if total_chars + len(snippet) > 2500:
                # Add truncated version of this snippet if it fits partially
                remaining = 2500 - total_chars
                if remaining > 100:  # Only add if we have meaningful space left
                    capped_snippets.append(snippet[:remaining] + "...")
                break
            capped_snippets.append(snippet)
            total_chars += len(snippet)
    
    # SMART DECISION: Should we actually use these snippets?
    # If snippets were retrieved but seem irrelevant (no overlap with question),
    # switch to "medical without docs" mode to avoid confusing the AI
    
    should_use_snippets = False
    if capped_snippets:
        # Check if any snippet has keyword overlap with the user's question
        user_lower = user_message.lower()
        user_keywords = set(user_lower.split())
        
        for snippet in capped_snippets:
            snippet_lower = snippet.lower()
            snippet_keywords = set(snippet_lower.split())
            
            # If there's significant overlap (at least 2 common words beyond stopwords),
            # consider snippets relevant
            common_words = user_keywords & snippet_keywords
            # Remove common stopwords
            stopwords = {"the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with", "by", "from", "i", "my", "me", "am", "is", "are", "was", "were", "have", "has", "had"}
            meaningful_overlap = common_words - stopwords
            
            if len(meaningful_overlap) >= 2:
                should_use_snippets = True
                break
    
    # If snippets aren't relevant, don't include them
    if not should_use_snippets:
        # Special case: If it's an overview question, FORCE inclusion of summary
        if is_overview and long_term_summary:
             logger.info(
                f"Context mode: MEDICAL (docs not relevant, but OVERVIEW requested) - "
                f"forcing summary inclusion"
            )
             return {
                "mode": "medical",
                "recent_messages": trimmed_recent,
                "doc_snippets": None,
                "long_term_summary": long_term_summary,
                "context_info": {
                    "mode": "medical_overview_summary_only",
                    "message_count": len(trimmed_recent),
                    "has_docs": True,
                    "has_summary": True,
                    "snippet_count": 0,
                    "snippets_filtered": True,
                    "is_overview": True,
                }
            }

        logger.info(
            f"Context mode: MEDICAL (docs available but not relevant, skipping summary for speed) - "
            f"{len(trimmed_recent)} messages"
        )
        
        return {
            "mode": "medical",
            "recent_messages": trimmed_recent,
            "doc_snippets": None,  # Don't include irrelevant snippets
            "long_term_summary": None,  # Skip summary to avoid timeout on simple questions
            "context_info": {
                "mode": "medical_docs_not_relevant",
                "message_count": len(trimmed_recent),
                "has_docs": True,
                "has_summary": False,  # Skipped for performance
                "snippet_count": 0,
                "snippets_filtered": True,
                "is_overview": is_overview,
            }
        }
    
    logger.info(
        f"Context mode: MEDICAL (with relevant docs) - "
        f"{len(trimmed_recent)} messages, "
        f"{len(capped_snippets) if capped_snippets else 0} snippets, "
        f"summary={'yes' if long_term_summary else 'no'}, "
        f"is_overview={is_overview}"
    )
    
    return {
        "mode": "medical",
        "recent_messages": trimmed_recent,
        "doc_snippets": capped_snippets,
        "long_term_summary": long_term_summary,
        "context_info": {
            "mode": "medical_with_docs",
            "message_count": len(trimmed_recent),
            "has_docs": True,
            "has_summary": bool(long_term_summary),
            "snippet_count": len(capped_snippets) if capped_snippets else 0,
            "total_snippet_chars": sum(len(s) for s in capped_snippets) if capped_snippets else 0,
            "is_overview": is_overview,
        }
    }


def format_context_for_prompt(
    doc_snippets: Optional[List[str]],
    long_term_summary: Optional[str],
) -> str:
    """
    Format document snippets and summary into a single context block for the prompt.
    
    Args:
        doc_snippets: List of relevant document excerpts
        long_term_summary: Long-term medical summary
        
    Returns:
        Formatted context string
    """
    parts = []
    
    if long_term_summary:
        parts.append("=== Long-term Medical Summary ===")
        parts.append(long_term_summary)
        parts.append("")
    
    if doc_snippets:
        parts.append("=== Relevant Excerpts from Documents ===")
        for i, snippet in enumerate(doc_snippets, 1):
            parts.append(f"\n[Excerpt {i}]")
            parts.append(snippet)
            parts.append("")
    
    if not parts:
        return "No additional medical context available for this question."
    
    return "\n".join(parts)
