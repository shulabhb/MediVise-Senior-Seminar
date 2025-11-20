"""
Memory helper functions for long-term user context management.

"""

from sqlalchemy.orm import Session
from typing import Optional
from .models_memory import UserMemory
import logging

logger = logging.getLogger(__name__)

# Constants
MEMORY_CATEGORY_MEDICAL_HISTORY = "medical_history"
MEMORY_KEY_AUTO_SUMMARY = "auto_summary"


def get_user_summary(db: Session, user_id: str) -> Optional[str]:
    """
    Retrieve the long-term medical summary for a user.
    
    Args:
        db: Database session
        user_id: Firebase UID
        
    Returns:
        Summary text if exists, None otherwise
    """
    try:
        mem = (
            db.query(UserMemory)
            .filter(
                UserMemory.user_id == user_id,
                UserMemory.category == MEMORY_CATEGORY_MEDICAL_HISTORY,
                UserMemory.key == MEMORY_KEY_AUTO_SUMMARY,
                UserMemory.is_active == True,
            )
            .order_by(UserMemory.last_updated.desc())
            .first()
        )
        
        if mem:
            logger.info(f"Retrieved summary for user {user_id[:8]}... (updated: {mem.last_updated})")
            return mem.value
        else:
            logger.info(f"No summary found for user {user_id[:8]}...")
            return None
            
    except Exception as e:
        logger.error(f"Error retrieving user summary: {e}")
        return None


def upsert_user_summary(db: Session, user_id: str, summary: str) -> bool:
    """
    Create or update the long-term medical summary for a user.
    
    Args:
        db: Database session
        user_id: Firebase UID
        summary: Summary text (200-300 words recommended)
        
    Returns:
        True if successful, False otherwise
    """
    try:
        # Check if summary already exists
        mem = (
            db.query(UserMemory)
            .filter(
                UserMemory.user_id == user_id,
                UserMemory.category == MEMORY_CATEGORY_MEDICAL_HISTORY,
                UserMemory.key == MEMORY_KEY_AUTO_SUMMARY,
            )
            .first()
        )
        
        if mem:
            # Update existing summary
            mem.value = summary
            mem.is_active = True
            mem.access_count += 1
            logger.info(f"Updated summary for user {user_id[:8]}... ({len(summary)} chars)")
        else:
            # Create new summary
            mem = UserMemory(
                user_id=user_id,
                category=MEMORY_CATEGORY_MEDICAL_HISTORY,
                key=MEMORY_KEY_AUTO_SUMMARY,
                value=summary,
                confidence=1.0,
                source="auto_generated",
                is_active=True,
                access_count=1,
            )
            db.add(mem)
            logger.info(f"Created new summary for user {user_id[:8]}... ({len(summary)} chars)")
        
        db.commit()
        return True
        
    except Exception as e:
        logger.error(f"Error upserting user summary: {e}")
        db.rollback()
        return False


def get_summary_stats(db: Session, user_id: str) -> dict:
    """
    Get statistics about user's memory summary.
    
    Args:
        db: Database session
        user_id: Firebase UID
        
    Returns:
        Dict with stats: exists, last_updated, access_count, length
    """
    try:
        mem = (
            db.query(UserMemory)
            .filter(
                UserMemory.user_id == user_id,
                UserMemory.category == MEMORY_CATEGORY_MEDICAL_HISTORY,
                UserMemory.key == MEMORY_KEY_AUTO_SUMMARY,
            )
            .first()
        )
        
        if mem:
            return {
                "exists": True,
                "last_updated": mem.last_updated.isoformat() if mem.last_updated else None,
                "access_count": mem.access_count,
                "length": len(mem.value) if mem.value else 0,
                "is_active": mem.is_active,
            }
        else:
            return {
                "exists": False,
                "last_updated": None,
                "access_count": 0,
                "length": 0,
                "is_active": False,
            }
            
    except Exception as e:
        logger.error(f"Error getting summary stats: {e}")
        return {"exists": False, "error": str(e)}



# PHASE 3: CORPUS BUILDING FOR LONG-TERM SUMMARY


def build_combined_user_corpus(
    db: Session,
    user_id: str,
    max_chars: int = 8000,
    max_messages: int = 50,
) -> str:
    """
    Build a combined text corpus from user's documents and recent messages.
    
    This corpus is used to generate the long-term medical summary.
    
    Args:
        db: Database session
        user_id: Firebase UID
        max_chars: Maximum total characters (to avoid timeout)
        max_messages: Maximum number of recent messages to include
        
    Returns:
        Combined text string ready for summarization
    """
    from .models import Document as DocumentModel, Message as MessageModel, Conversation
    
    parts = []
    total_chars = 0
    
    try:
        # 1. Get all user documents (prioritize recent ones)
        docs = (
            db.query(DocumentModel)
            .filter(DocumentModel.user_id == user_id)
            .order_by(DocumentModel.uploaded_at.desc())
            .limit(10)  # Max 10 most recent documents
            .all()
        )
        
        for doc in docs:
            if total_chars >= max_chars:
                break
            
            # Use content_preview if available, otherwise full_content (truncated)
            content = doc.content_preview or doc.full_content or ""
            if not content:
                continue
            
            # Truncate if needed
            remaining = max_chars - total_chars
            if len(content) > remaining:
                content = content[:remaining] + "..."
            
            parts.append(f"=== Document: {doc.filename} (uploaded {doc.uploaded_at.strftime('%Y-%m-%d') if doc.uploaded_at else 'recently'}) ===")
            parts.append(content)
            parts.append("")
            
            total_chars += len(content) + 100  # Account for headers
        
        # 2. Get recent important messages from conversations
        # Focus on user messages that contain medical keywords
        if total_chars < max_chars:
            messages = (
                db.query(MessageModel)
                .join(Conversation, MessageModel.conversation_id == Conversation.id)
                .filter(Conversation.user_id == user_id)
                .filter(MessageModel.sender == "user")  # Only user messages
                .order_by(MessageModel.created_at.desc())
                .limit(max_messages)
                .all()
            )
            
            medical_messages = []
            for msg in reversed(messages):  # Chronological order
                if total_chars >= max_chars:
                    break
                
                text = msg.text or ""
                if len(text) < 10:  # Skip very short messages
                    continue
                
                # Check if message contains medical keywords (reuse from llm_service)
                from .llm_service import MEDICAL_KEYWORDS, MEDICAL_REFERENCES
                text_lower = text.lower()
                is_medical = (
                    any(keyword in text_lower for keyword in MEDICAL_KEYWORDS) or
                    any(ref in text_lower for ref in MEDICAL_REFERENCES)
                )
                
                if is_medical:
                    remaining = max_chars - total_chars
                    if len(text) > remaining:
                        text = text[:remaining] + "..."
                    
                    medical_messages.append(text)
                    total_chars += len(text) + 50
            
            if medical_messages:
                parts.append("=== Recent Medical Questions/Concerns ===")
                parts.append("\n".join(f"- {msg}" for msg in medical_messages[:20]))  # Max 20 messages
                parts.append("")
        
        # 3. Combine everything
        if not parts:
            return "No medical information available yet. User has not uploaded documents or discussed medical topics."
        
        combined = "\n".join(parts)
        logger.info(f"Built corpus for user {user_id[:8]}...: {len(combined)} chars from {len(docs)} docs + {len(medical_messages) if 'medical_messages' in locals() else 0} messages")
        
        return combined
        
    except Exception as e:
        logger.error(f"Error building combined corpus: {e}")
        return "Error gathering user information for summary."

