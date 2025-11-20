from fastapi import FastAPI, HTTPException, Depends, UploadFile, File, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import Optional, List, Dict
from sqlalchemy.orm import Session
import os
import uuid
import shutil
from datetime import datetime, timedelta, timezone
import json
import logging
import re
try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except ImportError:
    # Fallback for older Python versions
    try:
        from backports.zoneinfo import ZoneInfo
    except ImportError:
        ZoneInfo = None
from .auth import get_current_user
from .database import get_db, create_tables, engine
from sqlalchemy import text
from .models import User, Conversation, Message as MessageModel, Document as DocumentModel, DocumentChunk
from .models_medication import Medication
from .models_appointment import Appointment
from .models_ocr import OCRDocument
from .models_memory import UserMemory, DocumentContext, MemoryInteraction, Base as MemoryBase
from .llm_service import summarize_document, answer_question, MedicalLLMService, should_use_memory
from .schemas_summary import SummaryRequest, SummaryResponse, ChatResponse, DocumentSnippet
from .retrieval import extract_snippets_by_document, extract_keywords_from_conversation, hybrid_retrieve_snippets
from .pdf_context_extractor import PDFContextExtractor
from .textops import chunk_text_with_overlap
from .embedding_service import embed_text
from .models_memory import UserMemory, DocumentContext, MemoryInteraction
from .config import MAX_CONTEXT_MESSAGES

# Initialize logger
logger = logging.getLogger(__name__)

def _convert_to_local_time(utc_dt: Optional[datetime], timezone_str: Optional[str] = None) -> Optional[str]:
    """
    Convert UTC datetime to local timezone and return as ISO string.
    If timezone_str is None or invalid, returns UTC ISO string.
    """
    if not utc_dt:
        return None
    
    # If no timezone specified or ZoneInfo not available, return UTC
    if not timezone_str or not ZoneInfo:
        return utc_dt.isoformat()
    
    try:
        # Ensure UTC datetime is timezone-aware
        if utc_dt.tzinfo is None:
            utc_dt = utc_dt.replace(tzinfo=timezone.utc)
        
        # Convert to user's timezone
        user_tz = ZoneInfo(timezone_str)
        local_dt = utc_dt.astimezone(user_tz)
        return local_dt.isoformat()
    except Exception as e:
        logger.warning(f"Failed to convert timezone {timezone_str}: {e}")
        # Fallback to UTC
        return utc_dt.isoformat()

def _clean_summary_formatting(text: str) -> str:
    """
    Simple, robust cleaning for LLM-generated summaries.
    Removes duplicates and fixes formatting.
    """
    if not text:
        return text
    
    lines = text.split('\n')
    seen_sections = set()
    cleaned_lines = []
    in_duplicate = False
    
    for line in lines:
        stripped = line.strip()
        
        # Check if this is a section header (## or **)
        is_header = False
        section_name = None
        
        if stripped.startswith('## '):
            is_header = True
            section_name = stripped[3:].lower().strip().rstrip(':')
        elif stripped.startswith('**') and (stripped.endswith('**') or stripped.endswith(':**')):
            is_header = True
            # Extract text between ** markers
            section_name = stripped.strip('*').strip(':').lower().strip()
        
        if is_header and section_name:
            # Check if we've seen this section before
            if section_name in seen_sections:
                in_duplicate = True
                continue
            else:
                seen_sections.add(section_name)
                in_duplicate = False
                # Normalize to ## format
                cleaned_lines.append(f"## {stripped.strip('*#: ').strip()}")
                cleaned_lines.append('')  # Blank line after header
                continue
        
        # Skip content if we're in a duplicate section
        if in_duplicate:
            continue
        
        # Keep regular lines
        if stripped:
            cleaned_lines.append(line)
        elif cleaned_lines and cleaned_lines[-1]:  # Avoid multiple blank lines
            cleaned_lines.append('')
    
    text = '\n'.join(cleaned_lines)
    
    # Simple cleanup
    text = re.sub(r'\n{3,}', '\n\n', text)  # Max 2 blank lines
    text = re.sub(r'^\*\*([^*\n]+)$', r'**\1**', text, flags=re.MULTILINE)  # Fix incomplete bold
    text = text.strip()
    
    return text

def _strip_emojis(text: str) -> str:
    try:
        import re
        emoji_pattern = re.compile(
            "[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF\U0001F1E0-\U0001F1FF\U00002700-\U000027BF\U000024C2-\U0001F251]",
            flags=re.UNICODE,
        )
        return emoji_pattern.sub("", text)
    except Exception:
        return text

def _detect_crisis(text: str) -> str:
    """Very lightweight crisis classifier. Returns a non-empty reason string if crisis-like."""
    try:
        t = (text or "").lower()
        if not t:
            return ""
        crisis_terms = {
            "suicide": ["suicidal", "suicide", "kill myself", "end my life", "want to die"],
            "self_harm": ["self harm", "cut myself", "hurt myself"],
            "overdose": ["overdose", "took too many"],
            "violence": ["hurt someone", "kill someone", "violence"],
            "panic": ["panic attack", "can't breathe", "hyperventilating", "heart racing"],
            "chest_pain": ["chest pain", "pressure in chest"],
            "stroke": ["one side weak", "face droop", "slurred speech"],
        }
        for reason, kws in crisis_terms.items():
            if any(k in t for k in kws):
                return reason
        return ""
    except Exception:
        return ""

def _crisis_response(reason: str) -> str:
    """Return an immediate, supportive, emoji-free message with US resources."""
    lines = []
    lines.append("I'm really sorry you're going through this. Your safety matters.")
    if reason == "panic":
        lines.append("If this feels urgent or you're in immediate danger, call 911 now.")
        lines.append("Quick grounding steps you can try right now:")
        lines.append("- Breathe in for 4 seconds, hold 4, out for 6. Repeat for 1–2 minutes.")
        lines.append("- Name 5 things you can see, 4 you can touch, 3 you can hear, 2 you can smell, 1 you can taste.")
    else:
        lines.append("If this is an emergency or you feel unsafe, call 911 now.")
    lines.append("")
    lines.append("24/7 confidential help in the U.S.:")
    lines.append("- Suicide & Crisis Lifeline: Call or text 988, or chat at 988lifeline.org")
    lines.append("- Crisis Text Line: Text HOME to 741741")
    lines.append("")
    lines.append("If you'd like, I can stay with you here, help you breathe, or connect this to next steps.")
    return "\n".join(lines)

app = FastAPI(title="MediVise API", version="0.1.0")

# Minimal request logging middleware
@app.middleware("http")
async def log_requests(request, call_next):
    import time
    start = time.time()
    response = None
    try:
        response = await call_next(request)
        return response
    finally:
        duration_ms = int((time.time() - start) * 1000)
        try:
            logger.debug(f"{request.method} {request.url.path} -> {getattr(response, 'status_code', '?')} in {duration_ms}ms")
        except Exception:
            pass

@app.get("/health")
def health_check():
    """Simple health check endpoint"""
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173", 
        "http://127.0.0.1:5173",
        "http://localhost:5174", 
        "http://127.0.0.1:5174",
        "http://localhost:5175", 
        "http://127.0.0.1:5175",
        "http://localhost:5176", 
        "http://127.0.0.1:5176",
        "http://localhost:5177", 
        "http://127.0.0.1:5177",
        "http://localhost:5178", 
        "http://127.0.0.1:5178"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _column_exists(conn, table: str, column: str) -> bool:
    try:
        result = conn.execute(text(f"PRAGMA table_info('{table}')"))
        cols = [row[1] for row in result.fetchall()]
        return column in cols
    except Exception:
        return False

def _ensure_sqlite_columns():
    # Add user_id columns if missing (SQLite only)
    with engine.begin() as conn:
        # ocr_documents.user_id
        if _column_exists(conn, "ocr_documents", "id") and not _column_exists(conn, "ocr_documents", "user_id"):
            conn.execute(text("ALTER TABLE ocr_documents ADD COLUMN user_id TEXT"))
        # documents.user_id
        if _column_exists(conn, "documents", "id") and not _column_exists(conn, "documents", "user_id"):
            conn.execute(text("ALTER TABLE documents ADD COLUMN user_id TEXT"))
        # messages.user_id
        if _column_exists(conn, "messages", "id") and not _column_exists(conn, "messages", "user_id"):
            conn.execute(text("ALTER TABLE messages ADD COLUMN user_id TEXT"))
        # conversations.user_id
        if _column_exists(conn, "conversations", "id") and not _column_exists(conn, "conversations", "user_id"):
            conn.execute(text("ALTER TABLE conversations ADD COLUMN user_id TEXT"))

@app.on_event("startup")
def startup_event():
    try:
        create_tables()
        _ensure_sqlite_columns()
        # Also create memory tables
        MemoryBase.metadata.create_all(bind=engine)
        print("Database tables created successfully")
    except Exception as e:
        print(f"Database connection failed: {e}")

# Include OCR router
from .routers_ocr import router as ocr_router
app.include_router(ocr_router)
# DB-backed conversations/messages helpers
def get_user_conversation(db: Session, user_id: str, conv_id: str) -> Conversation:
    return db.query(Conversation).filter(Conversation.id == conv_id, Conversation.user_id == user_id).first()

def _generate_conversation_title(first_message: str, max_length: int = 50) -> str:
    """
    Generate a smart conversation title from the first user message.
    
    Args:
        first_message: The first user message
        max_length: Maximum title length
        
    Returns:
        A concise, readable title
    """
    if not first_message or len(first_message.strip()) == 0:
        return "New conversation"
    
    # Clean the message
    title = first_message.strip()
    
    # Remove common prefixes
    prefixes_to_remove = [
        "hi ", "hey ", "hello ", "hi, ", "hey, ", "hello, ",
        "can you ", "could you ", "please ", "i want to ", "i need to ",
        "help me ", "i have a question about "
    ]
    title_lower = title.lower()
    for prefix in prefixes_to_remove:
        if title_lower.startswith(prefix):
            title = title[len(prefix):]
            break
    
    # Capitalize first letter
    if title:
        title = title[0].upper() + title[1:]
    
    # Truncate if too long
    if len(title) > max_length:
        # Try to cut at a word boundary
        title = title[:max_length].rsplit(' ', 1)[0] + "..."
    
    # Remove trailing punctuation except ...
    if title and not title.endswith("..."):
        title = title.rstrip('.,!?;:')
    
    return title if title else "New conversation"

def create_db_conversation(db: Session, user_id: str, title: str = "New conversation") -> Conversation:
    conv = Conversation(user_id=user_id, title=title)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv

def add_message(db: Session, conversation: Conversation, user_id: str, *, sender: str, text: str, document: Optional[dict] = None, created_at: Optional[datetime] = None) -> MessageModel:
    if conversation.user_id != user_id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    msg = MessageModel(
        conversation_id=conversation.id,
        sender=sender,
        text=text,
        document_data=document or None,
    )
    # Allow explicit timestamp override (useful for bot replies to match user message time)
    if created_at:
        msg.created_at = created_at
    db.add(msg)
    # Touch conversation updated_at
    conversation.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(msg)
    return msg

# Initialize services
# memory_service = UserMemoryService() # Removed as per edit hint
context_extractor = PDFContextExtractor()


# Include other routers
from .routers.medications import router as medications_router
from .routers.appointments import router as appointments_router
from .routers.medication_search import router as medication_search_router
from .routers.location_search import router as location_search_router
app.include_router(medications_router)
app.include_router(appointments_router)
app.include_router(medication_search_router)
app.include_router(location_search_router)

@app.get("/")
def read_root():
    return {"Hello": "MediVise API"}

@app.get("/test")
def test():
    return {"status": "OK", "message": "Backend is working"}

@app.get("/ai/health")
async def ai_health():
    """Check connectivity to the LLM server and list available models."""
    async with MedicalLLMService() as service:
        return await service.health()

# Essential routes for the frontend
from pydantic import BaseModel
from typing import Optional, List, Dict

class Message(BaseModel):
    id: str
    text: str
    sender: Optional[str] = "user"
    timestamp: datetime
    document: Optional[dict] = None
    suppressAssistant: Optional[bool] = False

class ChatMessage(BaseModel):
    conversation_id: Optional[str] = None
    message: Message

@app.post("/chat/send")
def send_chat_message(chat_message: ChatMessage, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Send a chat message"""
    user_id = current_user.get("uid")
    
    # For now, just return a simple response
    return {
        "conversation_id": chat_message.conversation_id or str(uuid.uuid4()),
        "message": {
            "id": str(uuid.uuid4()),
            "text": "I received your message: " + chat_message.message.text,
            "sender": "assistant",
            "timestamp": datetime.now()
        }
    }

# Compat endpoint expected by frontend
@app.post("/chat/message")
async def chat_message_compat(payload: dict = Body(...), current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    conv_id = payload.get("conversation_id") or payload.get("conversationId")
    
    # Extract message text early to use for title generation
    raw_msg = payload.get("message")
    if isinstance(raw_msg, str):
        msg = {"text": raw_msg}
    elif isinstance(raw_msg, dict):
        msg = raw_msg
    else:
        msg = {}
    
    user_text = (msg.get("text") or "").strip()
    
    # Create or get conversation
    if not conv_id:
        # Generate smart title from first message
        title = _generate_conversation_title(user_text)
        conv = create_db_conversation(db, uid, title=title)
    else:
        conv = get_user_conversation(db, uid, conv_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")

    # Continue with message processing
    top_sender = payload.get("sender")
    top_suppress = payload.get("suppressAssistant")
    top_doc = payload.get("document")
    # Extract user's timezone (e.g., "America/New_York", "Europe/London", etc.)
    # Frontend can send this via payload or we can detect from browser
    user_timezone = payload.get("timezone") or payload.get("tz") or None

    sender = (msg.get("sender") or top_sender or "user")
    

    # UPDATE TITLE IF THIS IS THE FIRST **USER** MESSAGE

    # Only update title if this is a USER message (not assistant welcome)
    if sender == "user" and conv_id:
        # Count only USER messages (exclude assistant welcome messages)
        existing_user_messages = (
            db.query(MessageModel)
            .filter(
                MessageModel.conversation_id == conv.id,
                MessageModel.sender == "user"  # Only count user messages, not assistant
            )
            .count()
        )
        
        # If this is the first user message and title is still default, update it
        # (The welcome message from assistant doesn't count)
        if existing_user_messages == 0 and user_text and conv.title in ["New conversation", "Conversation"]:
            new_title = _generate_conversation_title(user_text)
            conv.title = new_title
            db.commit()
            db.refresh(conv)
            logger.info(f"📝 Updated conversation title to: '{new_title}'")
    
    suppress_assistant = (
        (msg.get("suppressAssistant") if "suppressAssistant" in msg else None)
    )
    if suppress_assistant is None:
        suppress_assistant = bool(top_suppress) if top_suppress is not None else False
    document = msg.get("document") or top_doc or None
    sticky_doc_id = getattr(conv, "active_document_id", None)
    recent_messages: List[Dict[str, str]] = []

    # Persist user message
    user_msg = add_message(db, conv, uid, sender=sender, text=(msg.get("text") or ""), document=document)
    user_msg_timestamp = user_msg.created_at if user_msg.created_at else datetime.utcnow()

    # If user message and not suppressed, generate assistant reply and persist
    # Additional guard: skip auto-reply for placeholder uploads or empty text
    user_text = (msg.get("text") or "").strip()
    is_upload_placeholder = user_text.startswith("📄 Uploaded:") or user_text.lower().startswith("uploaded:")
    if sender == "user" and not suppress_assistant and not is_upload_placeholder:
        # CRISIS HANDLER: if message looks urgent, immediately reply with resources (no LLM)
        crisis_reason = _detect_crisis(user_text)
        if crisis_reason:
            reply_text = _crisis_response(crisis_reason)
            # Bot reply should appear right after user message (1 second later)
            bot_timestamp = user_msg_timestamp + timedelta(seconds=1)
            add_message(db, conv, uid, sender="assistant", text=reply_text, created_at=bot_timestamp)
            # Continue to return updated messages without calling LLM
        else:

            # Always try to get attached_doc if a document is referenced or pinned to the conversation
            attached_doc = None
            if document:
                try:
                    attached_id = None
                    if isinstance(document, dict):
                        attached_id = document.get("id") or document.get("doc_id")
                    elif isinstance(document, (str, int)):
                        attached_id = document
                    
                    if attached_id:
                        attached_doc = db.query(DocumentModel).filter(
                            DocumentModel.id == attached_id, 
                            DocumentModel.user_id == uid
                        ).first()
                        logger.info(f" Attached document: {attached_doc.filename if attached_doc else 'NOT FOUND'} (ID: {attached_id})")
                except Exception as e:
                    logger.warning(f"Failed to retrieve attached document: {e}")
                    attached_doc = None
            
            if not attached_doc and sticky_doc_id:
                attached_doc = db.query(DocumentModel).filter(
                    DocumentModel.id == sticky_doc_id,
                    DocumentModel.user_id == uid
                ).first()
                if attached_doc and attached_doc.full_content:
                    logger.info(f" Using pinned conversation document: {attached_doc.filename} (ID: {attached_doc.id})")
                else:
                    if conv.active_document_id:
                        conv.active_document_id = None
                        db.commit()
                    attached_doc = None
            
            if attached_doc and conv.active_document_id != attached_doc.id:
                conv.active_document_id = attached_doc.id
                db.commit()
            
            use_mem = should_use_memory(msg.get("text") or "") or bool(document) or bool(attached_doc)
            
            # Build conversation history once (shared by retrieval + context builder)
            hist_db = db.query(MessageModel).filter(
                MessageModel.conversation_id == conv.id
            ).order_by(MessageModel.id.desc()).limit(MAX_CONTEXT_MESSAGES).all()
            recent_messages = [
                {
                    "role": "assistant" if h.sender == "assistant" else "user",
                    "content": h.text or ""
                }
                for h in reversed(hist_db)
            ]
            
            snippets = []
            if use_mem:
                documents = []
                # If a specific document is attached, ONLY use that one (don't mix with other docs)
                if attached_doc and attached_doc.full_content:
                    documents.append({"id": str(attached_doc.id), "filename": attached_doc.filename, "full_content": attached_doc.full_content})
                    doc_label = "attached" if document else "active"
                    logger.info(f" Using {doc_label} document for context: {attached_doc.filename} (ID: {attached_doc.id})")
                else:
                    # No attached doc - fetch last 5 documents for general context
                    user_docs = db.query(DocumentModel).filter(
                        DocumentModel.user_id == uid
                    ).order_by(DocumentModel.uploaded_at.desc()).limit(5).all()
                    for d in user_docs:
                        if d.full_content:
                            documents.append({"id": str(d.id), "filename": d.filename, "full_content": d.full_content})
                    logger.info(f"📚 Using {len(documents)} recent documents for context")
                history_for_keywords = recent_messages[-6:] if len(recent_messages) > 6 else recent_messages
                keywords = extract_keywords_from_conversation(history_for_keywords)
                # Boost query terms when asking about prescriptions/medications
                user_lc = (msg.get("text") or "").lower()
                med_terms = []
                if any(k in user_lc for k in ["prescription","prescriptions","medication","medications","drug","dose","dosing","sig","strength"]):
                    med_terms = ["prescription","medications","drug","dose","strength","sig","directions"]
                query = (msg.get("text") or "") + " " + " ".join(keywords + med_terms)
                if documents:
                    snippets = await hybrid_retrieve_snippets(
                        db=db,
                        user_id=uid,
                        query=query,
                        documents=documents,
                        max_snippets=6
                    )
                    # If attached doc exists but retrieval returned nothing, try targeted snippet search for prescriptions
                    if attached_doc and attached_doc.full_content and not snippets:
                        try:
                            from .retrieval import extract_snippets
                            targeted = extract_snippets(attached_doc.full_content, "prescription medications drug strength sig dose directions", max_snippets=6)
                            snippets = targeted or []
                        except Exception:
                            pass

            # Friendly fallback: user mentions a PDF/report but no document attached and no snippets
            try:
                wants_doc_help = any(k in user_text.lower() for k in ["pdf", "report", "document"]) if user_text else False
                if wants_doc_help and not attached_doc and not snippets:
                    reply_text = (
                        "Sure — please upload the PDF or attach it here and I can walk you through the key findings, plain language explanations, and next steps."
                    )
                    from datetime import timedelta
                    bot_timestamp = user_msg_timestamp + timedelta(seconds=1)
                    add_message(db, conv, uid, sender="assistant", text=reply_text, created_at=bot_timestamp)
                    # Skip LLM call in this case
                    q = db.query(MessageModel).filter(MessageModel.conversation_id == conv.id).order_by(MessageModel.id.asc())
                    msgs = q.all()
                    def _msg_to_json(m: MessageModel):
                        return {
                            "id": m.id,
                            "text": m.text,
                            "sender": m.sender or "user",
                            "timestamp": _convert_to_local_time(m.created_at, user_timezone) or datetime.now().isoformat(),
                            "document": m.document_data or None,
                        }
                    return {
                        "conversation_id": conv.id,
                        "conversation": {
                            "id": conv.id,
                            "title": conv.title or "Conversation",
                            "created_at": _convert_to_local_time(conv.created_at, user_timezone),
                            "updated_at": _convert_to_local_time(conv.updated_at, user_timezone),
                        },
                        "messages": [_msg_to_json(m) for m in msgs],
                    }
            except Exception:
                pass

            try:

                # PHASE 2: SMART CONTEXT-AWARE CHAT

                from .memory_helpers import get_user_summary
                from .context_builder import build_smart_context
                
                async with MedicalLLMService() as service:
                    # Special case: Document upload with summary request
                    # Detect if user is asking for a summary of the attached document
                    is_summary_request = False
                    if document and user_text:
                        summary_keywords = ["summarize", "summary", "summarise", "sum up", "what does this say", "what's in this", "explain this document", "tell me about this"]
                        user_lower = user_text.lower()
                        is_summary_request = any(keyword in user_lower for keyword in summary_keywords)
                    
                    # Special case: Document upload with no text OR explicit summary request
                    if (document and (not user_text or is_summary_request)):
                        logger.info(f" Summary request detected - document: {document}, attached_doc: {attached_doc is not None}")
                        
                        if attached_doc and attached_doc.full_content:
                            logger.info(f" Summarizing document: {attached_doc.filename} ({len(attached_doc.full_content)} chars)")
                            try:
                                # Single fast call: structured summary (summary + highlights)
                                structured = await summarize_document(attached_doc.full_content)
                                summary_text = (structured.get("summary") or "").strip()
                                highlights = structured.get("highlights") or []

                                # Clean up the summary text with intelligent formatting
                                summary_text = _clean_summary_formatting(summary_text)
                                
                                # Format the final output
                                parts = []
                                if summary_text:
                                    parts.append(summary_text)
                                
                                # Only add highlights if they're not already in the summary
                                if highlights and "key highlights" not in summary_text.lower():
                                    parts.append("\n**Key highlights:**\n" + "\n".join(f"- {h}" for h in highlights))
                                
                                # Add a friendly follow-up prompt for PDF-only uploads
                                if not user_text:  # PDF-only case
                                    parts.append("\n\n---\n\n**Questions?** Feel free to ask me about any section above - I can explain medications, findings, or help you prepare questions for your doctor.")
                                
                                reply_text = "\n\n".join(parts).strip()
                            except Exception as e:
                                # Fallback
                                logger.error(f" Failed to summarize document: {e}")
                                reply_text = (
                                    "I had trouble processing that document. Could you try uploading it again? "
                                    "Make sure it's a PDF with readable text (not just images)."
                                )
                        else:
                            # Document was referenced but not found or has no content
                            logger.warning(f" Document referenced but not found or empty - document: {document}, attached_doc: {attached_doc}")
                            reply_text = (
                                "I couldn't find that document or it appears to be empty. "
                                "Please make sure the PDF uploaded successfully and try again."
                            )
                    else:
                        # Normal chat: Use smart context builder
                        # 1. Get long-term summary
                        long_term_summary = get_user_summary(db, uid)
                        
                        # 3. Check if user has documents
                        user_has_docs = db.query(DocumentModel).filter(
                            DocumentModel.user_id == uid
                        ).count() > 0
                        
                        # 4. Build smart context
                        context = build_smart_context(
                            user_message=user_text,
                            recent_messages=recent_messages,
                            is_medical=use_mem,
                            user_has_documents=user_has_docs,
                            long_term_summary=long_term_summary,
                            doc_snippets=[s.text for s in snippets] if snippets else None,
                        )
                        
                        # 5. Call new chat_with_patient method
                        reply_text = await service.chat_with_patient(
                            user_message=user_text,
                            recent_messages=context["recent_messages"],
                            mode=context["mode"],
                            doc_snippets=context["doc_snippets"],
                            long_term_summary=context["long_term_summary"],
                        )

                reply_text = _strip_emojis(reply_text or "").strip()
                # Bot reply should appear right after user message (1 second later)
                from datetime import timedelta
                bot_timestamp = user_msg_timestamp + timedelta(seconds=1)
                add_message(db, conv, uid, sender="assistant", text=reply_text, created_at=bot_timestamp)
                

                # PHASE 3: LONG-TERM MEMORY UPDATE TRIGGER

                # Check if we should rebuild the user's long-term summary
                try:
                    # Count total messages for this user
                    total_messages = (
                        db.query(MessageModel)
                        .join(Conversation, MessageModel.conversation_id == Conversation.id)
                        .filter(Conversation.user_id == uid)
                        .count()
                    )
                    
                    # Trigger rebuild every 25 messages
                    if total_messages % 25 == 0:
                        logger.info(f"Triggering summary rebuild for user {uid[:8]}... (message count: {total_messages})")
                        
                        # Build corpus in background (don't block response)
                        from .memory_helpers import build_combined_user_corpus, upsert_user_summary
                        
                        corpus = build_combined_user_corpus(db, uid, max_chars=8000)
                        
                        # Generate new summary
                        async with MedicalLLMService() as service:
                            new_summary = await service.build_long_term_summary(corpus)
                            
                            # Save to database
                            upsert_user_summary(db, uid, new_summary)
                            logger.info(f"✅ Updated long-term summary for user {uid[:8]}...")
                            
                except Exception as e:
                    # Don't fail the chat if summary update fails
                    logger.warning(f"Failed to update long-term summary: {e}")
                
            except HTTPException as he:
                # Graceful degradation: persist a friendly fallback response instead of failing 502
                logger.warning(f"AI reply failed (HTTPException): {he.detail}")
                fallback = (
                    "I'm having trouble reaching the AI right now, but your message was saved. "
                    "Please try again in a moment."
                )
                try:
                    from datetime import timedelta
                    bot_timestamp = user_msg_timestamp + timedelta(seconds=1)
                    add_message(db, conv, uid, sender="assistant", text=fallback, created_at=bot_timestamp)
                except Exception:
                    # If even persistence fails, continue returning existing messages
                    pass
            except Exception as e:
                # Graceful degradation for unexpected errors
                logger.exception("AI reply failed")
                fallback = (
                    "Something went wrong generating a reply. I saved your message—try sending again shortly."
                )
                try:
                    from datetime import timedelta
                    bot_timestamp = user_msg_timestamp + timedelta(seconds=1)
                    add_message(db, conv, uid, sender="assistant", text=fallback, created_at=bot_timestamp)
                except Exception:
                    pass

    # Return updated messages
    q = db.query(MessageModel).filter(MessageModel.conversation_id == conv.id).order_by(MessageModel.id.asc())
    msgs = q.all()
    def _msg_to_json(m: MessageModel):
        return {
            "id": m.id,
            "text": m.text,
            "sender": m.sender or "user",
            "timestamp": _convert_to_local_time(m.created_at, user_timezone) or datetime.now().isoformat(),
            "document": m.document_data or None,
        }
    return {
        "conversation_id": conv.id,
        "conversation": {
            "id": conv.id,
            "title": conv.title or "Conversation",
            "created_at": _convert_to_local_time(conv.created_at, user_timezone),
            "updated_at": _convert_to_local_time(conv.updated_at, user_timezone),
        },
        "messages": [_msg_to_json(m) for m in msgs],
    }

@app.get("/chat/conversations")
def get_conversations(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db), timezone: Optional[str] = None):
    """Get user's conversations (DB)."""
    uid = current_user.get("uid")
    convs = (
        db.query(Conversation)
        .filter(Conversation.user_id == uid)
        .order_by(Conversation.updated_at.desc())
        .all()
    )
    result = []
    for c in convs:
        result.append({
            "id": c.id,
            "title": c.title or "Conversation",
            "created_at": _convert_to_local_time(c.created_at, timezone),
            "updated_at": _convert_to_local_time(c.updated_at, timezone),
            "timestamp": _convert_to_local_time(c.updated_at, timezone) or _convert_to_local_time(c.created_at, timezone),
            "messages_count": db.query(MessageModel).filter(MessageModel.conversation_id == c.id).count(),
        })
    return result

@app.post("/chat/conversations")
def create_conversation(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Create a new conversation for the current user (DB)."""
    uid = current_user.get("uid")
    conv = create_db_conversation(db, uid, title="New conversation")
    return {"id": conv.id, "title": conv.title, "created_at": conv.created_at.isoformat() if conv.created_at else None}

@app.get("/chat/conversations/{conv_id}")
def get_conversation(conv_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db), limit: int = 200, before: Optional[int] = None, timezone: Optional[str] = None):
    """Return the user's conversation with messages (DB)."""
    uid = current_user.get("uid")
    conv = get_user_conversation(db, uid, conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    q = db.query(MessageModel).filter(MessageModel.conversation_id == conv.id)
    if before is not None:
        q = q.filter(MessageModel.id < before)
    msgs = q.order_by(MessageModel.id.asc()).limit(limit).all()
    def _msg_to_json(m: MessageModel):
        return {
            "id": m.id,
            "text": m.text,
            "sender": m.sender or "user",
            "timestamp": _convert_to_local_time(m.created_at, timezone) or datetime.now().isoformat(),
            "document": m.document_data or None,
        }
    return {
        "id": conv.id,
        "title": conv.title or "Conversation",
        "created_at": _convert_to_local_time(conv.created_at, timezone),
        "updated_at": _convert_to_local_time(conv.updated_at, timezone),
        "messages": [_msg_to_json(m) for m in msgs],
    }

@app.delete("/chat/conversations/{conv_id}")
def delete_conversation(conv_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    conv = get_user_conversation(db, uid, conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    db.query(MessageModel).filter(MessageModel.conversation_id == conv.id).delete()
    db.delete(conv)
    db.commit()
    return {"ok": True, "deleted_id": conv_id}

@app.patch("/chat/conversations/{conv_id}")
def patch_conversation(conv_id: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    conv = get_user_conversation(db, uid, conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    updated = False
    if "title" in payload and payload["title"]:
        conv.title = payload["title"]
        updated = True
    if "starred" in payload:
        conv.starred = bool(payload["starred"])
        updated = True
    if updated:
        conv.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(conv)
    return {
        "id": conv.id,
        "title": conv.title,
        "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
        "timestamp": conv.updated_at.isoformat() if conv.updated_at else None,
    }

def _doc_to_json(d: DocumentModel, include_preview: bool = False):
    result = {
        "id": str(d.id),
        "filename": d.filename,
        "documentType": d.document_type,
        "uploadDate": (d.uploaded_at.isoformat() if getattr(d, "uploaded_at", None) else datetime.now().isoformat()),
        "fileSize": getattr(d, "file_size", 0),
        "user_id": d.user_id,
    }
    if include_preview:
        result["content_preview"] = getattr(d, "content_preview", "") or ""
        # Only include full_content in upload response, not in list views for performance
        result["full_content"] = getattr(d, "full_content", "") or ""
    return result

@app.get("/documents")
def get_documents(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    docs = db.query(DocumentModel).filter(DocumentModel.user_id == uid).order_by(DocumentModel.uploaded_at.desc()).all()
    return [ _doc_to_json(d) for d in docs ]

@app.post("/documents/upload")
async def upload_document(file: UploadFile = File(...), current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Upload a document with basic content extraction"""
    try:
        uid = current_user.get("uid")
        os.makedirs("/tmp/medivise_docs", exist_ok=True)
        doc_id = str(uuid.uuid4())
        dest_path = f"/tmp/medivise_docs/{doc_id}_{file.filename}"
        
        # Save the file
        with open(dest_path, "wb") as out:
            shutil.copyfileobj(file.file, out)
        size = os.path.getsize(dest_path)
        
        # Basic content extraction (simplified for now)
        content_preview = ""
        full_content = ""
        
        try:
            if file.content_type == "application/pdf" or (file.filename and file.filename.lower().endswith('.pdf')):
                # Try to extract text using OCR service
                from .ocr_service import ocr_pages_from_bytes
                with open(dest_path, "rb") as f:
                    pdf_bytes = f.read()
                
                # Use the correct function signature - returns (results, full_text, processing_ms)
                ocr_results, full_text, processing_ms = ocr_pages_from_bytes(pdf_bytes, file.content_type or "application/pdf")
                
                if full_text and len(full_text.strip()) > 0:
                    full_content = full_text
                    content_preview = full_content[:500] + "..." if len(full_content) > 500 else full_content
                    logger.info(f"Successfully extracted {len(full_content)} characters from PDF in {processing_ms}ms")
                else:
                    content_preview = f"PDF document: {file.filename} (no text extracted)"
                    logger.warning(f"No text extracted from PDF: {file.filename}")
            else:
                content_preview = f"Document: {file.filename}"
                
        except Exception as e:
            logger.error(f"Failed to extract content from PDF: {e}")
            content_preview = f"Document: {file.filename} (extraction failed)"
        
        # Create document record
        doc = DocumentModel(
            user_id=uid,
            filename=file.filename,
            original_name=file.filename,
            file_path=dest_path,
            file_size=size,
            content_preview=content_preview,
            full_content=full_content,
            document_type=file.content_type or "application/pdf",
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)

        # Chunk and Embed (Phase 1)
        if full_content and len(full_content) > 100:
            try:
                logger.info(f"Chunking and embedding document {doc.id}...")
                chunks = chunk_text_with_overlap(full_content)
                
                doc_chunks = []
                for idx, chunk_text in chunks:
                    embedding = []
                    try:
                        embedding = await embed_text(chunk_text)
                    except Exception as e:
                        logger.warning(f"Failed to embed chunk {idx} for doc {doc.id}: {e}")
                    
                    doc_chunk = DocumentChunk(
                        user_id=uid,
                        document_id=doc.id,
                        chunk_text=chunk_text,
                        embedding=embedding,
                        order_index=idx
                    )
                    doc_chunks.append(doc_chunk)
                
                db.add_all(doc_chunks)
                db.commit()
                logger.info(f"Successfully embedded {len(chunks)} chunks for document {doc.id}")
            except Exception as e:
                logger.error(f"Error during chunking/embedding for doc {doc.id}: {e}")
                # Don't fail upload
        
        # Extract context from PDF for memory building (synchronous for now)
        try:
            if full_content and len(full_content) > 100:  # Only extract if we have substantial content
                # Extract context using the PDF context extractor
                context_data = context_extractor.extract_context(full_content)
                
                # Create document context record
                doc_context = DocumentContext(
                    user_id=uid,
                    document_id=doc.id,
                    medications=context_data['medications'],
                    conditions=context_data['conditions'],
                    allergies=context_data['allergies'],
                    vital_signs=context_data['vital_signs'],
                    lab_results=context_data['lab_results'],
                    procedures=context_data['procedures'],
                    providers=context_data['providers'],
                    extraction_confidence=context_data['extraction_confidence']
                )
                db.add(doc_context)
                db.commit()
                
                logger.info(f"Extracted context from document {doc.id}: {len(context_data['medications'])} medications, {len(context_data['conditions'])} conditions")
        except Exception as e:
            logger.error(f"Failed to extract context from document {doc.id}: {e}")
            # Don't fail the upload if context extraction fails
        
        # PHASE 3: TRIGGER SUMMARY UPDATE ON DOCUMENT UPLOAD

        # Rebuild user's long-term summary when they upload a new document
        try:
            logger.info(f"Triggering summary rebuild for user {uid[:8]}... (new document uploaded)")
            
            from .memory_helpers import build_combined_user_corpus, upsert_user_summary
            from .llm_service import MedicalLLMService
            import asyncio
            
            # Build corpus
            corpus = build_combined_user_corpus(db, uid, max_chars=8000)
            
            # Generate new summary (run async in sync context)
            async def update_summary():
                async with MedicalLLMService() as service:
                    new_summary = await service.build_long_term_summary(corpus)
                    upsert_user_summary(db, uid, new_summary)
                    logger.info(f"✅ Updated long-term summary for user {uid[:8]}... (document upload)")
            
            # Run the async function
            asyncio.run(update_summary())
            
        except Exception as e:
            # Don't fail the upload if summary update fails
            logger.warning(f"Failed to update long-term summary after document upload: {e}")
        
        return {"document": _doc_to_json(doc, include_preview=True)}
        
    except Exception as e:
        logger.error(f"Error uploading document: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to upload document: {str(e)}")

@app.get("/documents/{doc_id}")
def get_document_meta(doc_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    d = db.query(DocumentModel).filter(DocumentModel.id == doc_id, DocumentModel.user_id == uid).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document not found")
    return _doc_to_json(d)

@app.get("/documents/{doc_id}/text")
def get_document_text(doc_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Get the extracted text content from a document"""
    uid = current_user.get("uid")
    d = db.query(DocumentModel).filter(DocumentModel.id == doc_id, DocumentModel.user_id == uid).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document not found")
    
    return {
        "document_id": doc_id,
        "filename": d.filename,
        "extracted_text": d.full_content or "No text extracted",
        "text_length": len(d.full_content) if d.full_content else 0,
        "preview": d.content_preview or "No preview available"
    }

@app.get("/documents/{doc_id}/context")
def get_document_context(doc_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Get the extracted medical context from a document"""
    uid = current_user.get("uid")
    d = db.query(DocumentModel).filter(DocumentModel.id == doc_id, DocumentModel.user_id == uid).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Get the document context
    doc_context = db.query(DocumentContext).filter(
        DocumentContext.document_id == doc_id,
        DocumentContext.user_id == uid
    ).first()
    
    if not doc_context:
        return {
            "document_id": doc_id,
            "filename": d.filename,
            "message": "No context extracted yet",
            "extracted_text_available": bool(d.full_content)
        }
    
    return {
        "document_id": doc_id,
        "filename": d.filename,
        "medications": doc_context.medications or [],
        "conditions": doc_context.conditions or [],
        "allergies": doc_context.allergies or [],
        "vital_signs": doc_context.vital_signs or {},
        "lab_results": doc_context.lab_results or {},
        "procedures": doc_context.procedures or [],
        "providers": doc_context.providers or [],
        "extraction_confidence": doc_context.extraction_confidence,
        "last_extracted": doc_context.last_extracted.isoformat() if doc_context.last_extracted else None
    }

@app.get("/documents/{doc_id}/file")
def get_document_file(doc_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    d = db.query(DocumentModel).filter(DocumentModel.id == doc_id, DocumentModel.user_id == uid).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document not found")
    return FileResponse(d.file_path, media_type=d.document_type, filename=d.filename)

@app.patch("/documents/{doc_id}")
def update_document(doc_id: str, update_data: dict, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    d = db.query(DocumentModel).filter(DocumentModel.id == doc_id, DocumentModel.user_id == uid).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document not found")
    
    if "filename" in update_data:
        d.filename = update_data["filename"]
        db.commit()
        db.refresh(d)
    
    return _doc_to_json(d)

@app.delete("/documents/{doc_id}")
def delete_document(doc_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    d = db.query(DocumentModel).filter(DocumentModel.id == doc_id, DocumentModel.user_id == uid).first()
    if not d:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Delete the file from disk
    try:
        if os.path.exists(d.file_path):
            os.remove(d.file_path)
    except Exception as e:
        print(f"Warning: Could not delete file {d.file_path}: {e}")
    
    # Delete from database
    db.delete(d)
    db.commit()
    
    return {"message": "Document deleted successfully"}

# User profile endpoints expected by frontend
@app.get("/users/me")
def get_user_profile(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    email = current_user.get("email")
    user = db.query(User).filter(User.firebase_uid == uid).first()
    if not user:
        raise HTTPException(status_code=404, detail="User profile not found")
    return {
        "user": {
            "id": user.id,
            "firebase_uid": user.firebase_uid,
            "username": user.username or "",
            "email": user.email or "",
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
        }
    }

class CreateUserPayload(BaseModel):
    username: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None

@app.post("/users")
def create_or_update_user(payload: CreateUserPayload, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    email = current_user.get("email")

    # Username uniqueness check if provided
    if payload.username:
        taken = db.query(User).filter(User.username == payload.username).first()
        if taken and taken.firebase_uid != uid:
            raise HTTPException(status_code=409, detail="Username already taken")

    user = db.query(User).filter(User.firebase_uid == uid).first()
    if not user:
        user = User(firebase_uid=uid, email=email)
        db.add(user)

    # Update provided fields
    if payload.username is not None:
        user.username = payload.username
    if payload.first_name is not None:
        user.first_name = payload.first_name
    if payload.last_name is not None:
        user.last_name = payload.last_name

    db.commit()
    db.refresh(user)

    return {
        "user": {
            "id": user.id,
            "firebase_uid": user.firebase_uid,
            "username": user.username or "",
            "email": user.email or "",
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
        }
    }

@app.delete("/users/me")
def delete_user_profile(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = current_user.get("uid")
    user = db.query(User).filter(User.firebase_uid == uid).first()
    if not user:
        raise HTTPException(status_code=404, detail="User profile not found")
    
    # Delete all user data (conversations, messages, documents, medications, appointments)
    # This ensures complete data cleanup when account is deleted
    
    # Delete conversations and their messages
    conversations = db.query(Conversation).filter(Conversation.user_id == uid).all()
    for conv in conversations:
        # Delete messages in this conversation
        db.query(MessageModel).filter(MessageModel.conversation_id == conv.id).delete()
        # Delete the conversation
        db.delete(conv)
    
    # Delete documents
    documents = db.query(DocumentModel).filter(DocumentModel.user_id == uid).all()
    for doc in documents:
        # Delete the file from disk
        try:
            if os.path.exists(doc.file_path):
                os.remove(doc.file_path)
        except Exception as e:
            print(f"Warning: Could not delete file {doc.file_path}: {e}")
        # Delete the document record
        db.delete(doc)
    
    # Delete medications
    db.query(Medication).filter(Medication.user_id == uid).delete()
    
    # Delete appointments
    db.query(Appointment).filter(Appointment.user_id == uid).delete()
    
    # Delete OCR documents
    db.query(OCRDocument).filter(OCRDocument.user_id == uid).delete()
    
    # Finally, delete the user profile
    db.delete(user)
    db.commit()
    
    return {"message": "User account and all associated data deleted successfully"}

@app.get("/public/check-username/{username}")
def check_username(username: str, db: Session = Depends(get_db)):
    exists = db.query(User).filter(User.username == username).first() is not None
    return {"available": not exists}

# LLM Integration Endpoints
class DocumentSummaryRequest(BaseModel):
    document_text: str

class MedicalQuestionRequest(BaseModel):
    document_text: str
    question: str

class ConversationalChatRequest(BaseModel):
    user_message: str
    context_document: Optional[str] = None
    conversation_history: List[Dict[str, str]] = []
    user_documents: List[Dict[str, str]] = []
    include_insights: bool = True
    conversational_mode: bool = True

@app.post("/ai/summarize")
async def summarize_medical_document(
    request: DocumentSummaryRequest, 
    current_user: dict = Depends(get_current_user)
):
    """
    Summarize a medical document using AI
    """
    try:
        result = await summarize_document(request.document_text)
        return {
            "success": True,
            "summary": result["summary"],
            "medications": result["medications"],
            "highlights": result["highlights"],
            "processed_at": result["processed_at"],
            "model_used": result["model_used"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to summarize document: {str(e)}")

@app.post("/ai/ask-question")
async def ask_medical_question(
    request: MedicalQuestionRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Ask a question about a medical document using AI
    """
    try:
        result = await answer_question(request.document_text, request.question)
        return {
            "success": True,
            "question": result["question"],
            "answer": result["answer"],
            "answered_at": result["answered_at"],
            "model_used": result["model_used"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to answer question: {str(e)}")

@app.post("/ai/summarize-document/{doc_id}")
async def summarize_document_by_id(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Summarize a document by its ID using AI
    """
    uid = current_user.get("uid")
    
    # Get the document
    doc = db.query(DocumentModel).filter(
        DocumentModel.id == doc_id, 
        DocumentModel.user_id == uid
    ).first()
    
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Get the document text (from OCR or direct content)
    document_text = doc.full_content or doc.content_preview or ""
    
    logger.info(f"📄 Fetched document {doc_id} for summarization:")
    logger.info(f"   Filename: {doc.filename}")
    logger.info(f"   Full content: {len(doc.full_content or '')} chars")
    logger.info(f"   Content preview: {len(doc.content_preview or '')} chars")
    logger.info(f"   Using: {'full_content' if doc.full_content else 'content_preview' if doc.content_preview else 'EMPTY'}")
    if document_text:
        logger.info(f"   Text preview: {document_text[:200]}...")
    
    if not document_text.strip():
        raise HTTPException(status_code=400, detail="Document has no text content to summarize")
    
    try:
        result = await summarize_document(document_text)
        
        # Update the document with the summary
        doc.content_preview = result["summary"]
        db.commit()
        
        return {
            "success": True,
            "document_id": doc_id,
            "summary": result["summary"],
            "medications": result["medications"],
            "highlights": result["highlights"],
            "processed_at": result["processed_at"],
            "model_used": result["model_used"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to summarize document: {str(e)}")

@app.post("/ai/ask-document-question/{doc_id}")
async def ask_document_question(
    doc_id: str,
    question: str = Body(..., embed=True),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Ask a question about a specific document using AI
    """
    uid = current_user.get("uid")
    
    # Get the document
    doc = db.query(DocumentModel).filter(
        DocumentModel.id == doc_id, 
        DocumentModel.user_id == uid
    ).first()
    
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Get the document text
    document_text = doc.full_content or doc.content_preview or ""
    
    if not document_text.strip():
        raise HTTPException(status_code=400, detail="Document has no text content")
    
    try:
        result = await answer_question(document_text, question)
        
        return {
            "success": True,
            "document_id": doc_id,
            "question": result["question"],
            "answer": result["answer"],
            "answered_at": result["answered_at"],
            "model_used": result["model_used"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to answer question: {str(e)}")

@app.post("/ai/chat")
async def conversational_medical_chat(
    request: ConversationalChatRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Enhanced conversational medical chat with context awareness
    """
    try:
        from .llm_service import MedicalLLMService
        
        async with MedicalLLMService() as service:
            # Lightweight greeting shortcut (no LLM call)
            try:
                msg_norm = (request.user_message or "").strip().lower()
                if msg_norm in {"hi", "hello", "hey"} and len(msg_norm) < 6:
                    return {
                        "success": True,
                        "response": "Hi! I’m MediVise. I can explain your documents, clarify meds, and prep you for visits. Upload a file or ask a question to start.",
                        "conversation_id": None,
                        "timestamp": datetime.now().isoformat(),
                        "model_used": service.model_name,
                        "context_used": False
                    }
            except Exception:
                pass
            # Build context from user documents and conversation history
            context_info = ""
            
            # Add user documents context
            if request.user_documents:
                context_info += "USER'S MEDICAL DOCUMENTS:\n"
                for doc in request.user_documents:
                    context_info += f"- {doc.get('filename', 'Unknown')}: {doc.get('summary', 'No summary available')}\n"
                context_info += "\n"
            
            # Add conversation history context
            if request.conversation_history:
                context_info += "RECENT CONVERSATION:\n"
                for msg in request.conversation_history[-6:]:  # Last 6 messages for context
                    role = msg.get('role', 'unknown')
                    content = msg.get('content', '')
                    context_info += f"{role.upper()}: {content}\n"
                context_info += "\n"
            
            # Create enhanced system prompt for conversational mode
            system_prompt = f"""You are a friendly AI health assistant.
Write responses in 3–6 short sentences.
Use a warm, conversational tone.
Add gentle structure with line breaks or short lists when useful.
Avoid over-formality; be approachable and empathetic.
End with a supportive closing line (e.g., “Would you like me to explain that more?”).

You are MediVise, an advanced medical AI assistant with human-level conversational capabilities. You help patients understand their medical information in a warm, empathetic, and professional manner.

CONTEXT INFORMATION:
{context_info}

YOUR CAPABILITIES:
- Provide clear, empathetic explanations of medical information
- Answer questions about medications, conditions, and treatments
- Offer practical health insights and recommendations
- Maintain conversation flow and remember context
- Provide emotional support while being medically accurate

CONVERSATION STYLE:
- Be warm, supportive, and human-like
- Use "I understand" and "That makes sense" to show empathy
- Ask follow-up questions when appropriate
- Provide actionable advice and next steps
- Use simple language while maintaining medical accuracy

IMPORTANT GUIDELINES:
- Always remind users to consult healthcare providers for medical decisions
- Never provide diagnostic advice or replace professional medical care
- For urgent medical concerns, direct users to emergency services
- Be honest about limitations and encourage professional consultation
- Maintain patient privacy and confidentiality

Current user message: {request.user_message}

Respond as a caring, knowledgeable medical assistant who truly wants to help."""

            # Get the AI response
            response = await service._make_request(request.user_message, system_prompt)
            
            # Add medical insights if requested
            insights = ""
            if request.include_insights and request.user_documents:
                insights = "\n\n💡 **Medical Insights:**\n"
                insights += "- I can see you have medical documents uploaded. Would you like me to analyze any specific document?\n"
                insights += "- I can help explain medications, conditions, or treatment plans from your records.\n"
                insights += "- Feel free to ask me about any medical terms or instructions you don't understand.\n"
            
            return {
                "success": True,
                "response": response + insights,
                "conversation_id": None,  # Will be handled by frontend
                "timestamp": datetime.now().isoformat(),
                "model_used": service.model_name,
                "context_used": len(request.user_documents) > 0 or len(request.conversation_history) > 0
            }
            
    except Exception as e:
        logger.error(f"Error in conversational chat: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to process chat request: {str(e)}")

# New Enhanced AI Endpoints

@app.post("/ai/summarize/document/{doc_id}", response_model=SummaryResponse)
async def summarize_document_by_id_enhanced(
    doc_id: str,
    request: SummaryRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Enhanced document summarization using map-reduce pattern with citations and risk assessment.
    """
    uid = current_user.get("uid")
    
    # Get the document
    doc = db.query(DocumentModel).filter(
        DocumentModel.id == doc_id, 
        DocumentModel.user_id == uid
    ).first()
    
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Get the document text (from OCR or direct content)
    document_text = doc.full_content or doc.content_preview or ""
    
    if not document_text.strip():
        raise HTTPException(status_code=400, detail="Document has no text content to summarize")
    
    try:
        async with MedicalLLMService() as service:
            result = await service.summarize_text_map_reduce(
                text=document_text,
                style=request.style,
                doc_id=int(doc_id)
            )
            
            # Update the document with the summary preview
            if result.sections:
                preview_text = result.sections[0].title + ": " + "; ".join(result.sections[0].bullets[:2])
                doc.content_preview = preview_text[:500]  # Limit preview length
                db.commit()
            
            return result
            
    except Exception as e:
        logger.error(f"Error in enhanced document summarization: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to summarize document: {str(e)}")

@app.post("/ai/chat/enhanced", response_model=ChatResponse)
async def enhanced_conversational_chat(
    request: ConversationalChatRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Enhanced conversational chat with automatic document context injection.
    """
    try:
        uid = current_user.get("uid")
        
        # Decide whether to use memory/docs for this message
        use_mem = should_use_memory(request.user_message)

        documents = []
        user_memories = []
        snippets = []

        if use_mem:
            # Get user's recent documents for context
            user_docs = db.query(DocumentModel).filter(
                DocumentModel.user_id == uid
            ).order_by(DocumentModel.uploaded_at.desc()).limit(5).all()

            # Convert to dict format for retrieval
            for doc in user_docs:
                if doc.full_content:
                    documents.append({
                        'id': str(doc.id),
                        'filename': doc.filename,
                        'full_content': doc.full_content
                    })

            # Get relevant user memories
            # user_memories = await memory_service.get_relevant_memories( # Removed as per edit hint
            #     db, uid, request.user_message, limit=5
            # )

            # Extract keywords from conversation history
            keywords = extract_keywords_from_conversation(request.conversation_history)
            query = request.user_message + " " + " ".join(keywords)

            # Retrieve relevant snippets (Hybrid: Semantic + Keyword)
            snippets = await hybrid_retrieve_snippets(
                db=db,
                user_id=uid,
                query=query,
                documents=documents,
                max_snippets=5
            )
        
        async with MedicalLLMService() as service:
            # Lightweight greeting shortcut (no LLM call)
            try:
                msg_norm = (request.user_message or "").strip().lower()
                if msg_norm in {"hi", "hello", "hey"} and len(msg_norm) < 6:
                    return ChatResponse(
                        answer="Hi! I’m MediVise. I can explain your documents, clarify meds, and prep you for visits. Upload a file or ask a question to start.",
                        citations=[],
                        context_used=False,
                        model_used=service.model_name,
                        timestamp=datetime.now().isoformat()
                    )
            except Exception:
                pass
            if use_mem and (snippets): # Removed user_memories from condition
                # Use RAG with document context and user memories
                enhanced_snippets = []
                
                # Add document snippets
                for snippet in snippets:
                    enhanced_snippets.append(snippet)
                
                # Add memory snippets
                # for memory in user_memories: # Removed as per edit hint
                #     memory_snippet = DocumentSnippet( # Removed as per edit hint
                #         text=f"User memory: {memory['value']}", # Removed as per edit hint
                #         citation=f"memory:{memory['category']}:{memory['key']}", # Removed as per edit hint
                #         relevance_score=memory['confidence'] # Removed as per edit hint
                #     ) # Removed as per edit hint
                #     enhanced_snippets.append(memory_snippet) # Removed as per edit hint
                
                result = await service.rag_answer(request.user_message, enhanced_snippets)

                # Preface gently when referencing prior info
                if result and result.answer:
                    preface = "From what you’ve shared before, here’s what I can tell:"
                    result.answer = f"{preface}\n\n{result.answer}"
                
                # Learn from this interaction
                # await memory_service.learn_from_chat( # Removed as per edit hint
                #     db, uid, request.user_message, result.answer,  # Removed as per edit hint
                #     {'documents_used': len(documents), 'memories_used': len(user_memories)} # Removed as per edit hint
                # ) # Removed as per edit hint
                
            else:
                # Fallback to general conversation with user memories
                # For generic/greeting queries, avoid calling out memories/documents explicitly
                memory_context = ""
                
                system_prompt = f"""You are MediVise, an advanced medical AI assistant. Help the user with their medical questions in a warm, professional manner.

CONVERSATION HISTORY:
{chr(10).join([f"{msg.get('role', 'unknown')}: {msg.get('content', '')}" for msg in request.conversation_history[-4:]])}
{memory_context}

USER MESSAGE: {request.user_message}

Provide a helpful response. If you need specific medical information, suggest they upload relevant documents."""
                
                answer = await service._make_request(request.user_message, system_prompt)
                result = ChatResponse(
                    answer=answer,
                    citations=[],
                    context_used=False,
                    model_used=service.model_name,
                    timestamp=datetime.now().isoformat()
                )
                
                # Learn from this interaction
                # await memory_service.learn_from_chat( # Removed as per edit hint
                #     db, uid, request.user_message, result.answer,  # Removed as per edit hint
                #     {'memories_used': len(user_memories)} # Removed as per edit hint
                # ) # Removed as per edit hint
            
            return result
            
    except Exception as e:
        logger.error(f"Error in enhanced chat: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to process chat request: {str(e)}")

@app.post("/ai/ask-document-question/{doc_id}", response_model=ChatResponse)
async def ask_document_question_enhanced(
    doc_id: str,
    question: str = Body(..., embed=True),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Enhanced document Q&A with snippet retrieval and citations.
    """
    uid = current_user.get("uid")
    
    # Get the document
    doc = db.query(DocumentModel).filter(
        DocumentModel.id == doc_id, 
        DocumentModel.user_id == uid
    ).first()
    
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Get the document text
    document_text = doc.full_content or doc.content_preview or ""
    
    if not document_text.strip():
        raise HTTPException(status_code=400, detail="Document has no text content")
    
    try:
        # Extract relevant snippets from the document
        from .retrieval import extract_snippets
        snippets = extract_snippets(document_text, question, max_snippets=6)
        
        # Add document context to citations
        for snippet in snippets:
            snippet.citation = f"doc:{doc_id} {snippet.citation}"
        
        async with MedicalLLMService() as service:
            result = await service.rag_answer(question, snippets)
            return result
            
    except Exception as e:
        logger.error(f"Error in enhanced document Q&A: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to answer question: {str(e)}")

# Memory Management Endpoints

@app.get("/memory/summary")
def get_memory_summary(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a summary of user's memories."""
    try:
        uid = current_user.get("uid")
        
        # Use the existing helper to retrieve summary
        from .memory_helpers import get_user_summary, get_summary_stats
        summary_text = get_user_summary(db, uid)
        stats = get_summary_stats(db, uid)
        
        if summary_text:
            return {
                "summary": summary_text,
                "last_updated": stats.get("last_updated")
            }
        else:
            return {
                "summary": "Medical history summary not available yet. Upload documents or chat about your health and we’ll build it over time.",
                "last_updated": None
            }
    except Exception as e:
        logger.error(f"Error getting memory summary: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get memory summary: {str(e)}")

@app.get("/memory/search")
async def search_memories(
    query: str,
    category: Optional[str] = None,
    limit: int = 10,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Search user's memories."""
    try:
        uid = current_user.get("uid")
        # memories = await memory_service.get_relevant_memories(db, uid, query, limit) # Removed as per edit hint
        # return {"memories": memories, "query": query, "count": len(memories)} # Removed as per edit hint
        return {"message": "Memory search endpoint is currently disabled."} # Placeholder
    except Exception as e:
        logger.error(f"Error searching memories: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to search memories: {str(e)}")

@app.delete("/memory/{memory_id}")
async def delete_memory(
    memory_id: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a specific memory."""
    try:
        uid = current_user.get("uid")
        memory = db.query(UserMemory).filter(
            UserMemory.id == memory_id,
            UserMemory.user_id == uid
        ).first()
        
        if not memory:
            raise HTTPException(status_code=404, detail="Memory not found")
        
        memory.is_active = False
        db.commit()
        
        return {"message": "Memory deleted successfully", "memory_id": memory_id}
    except Exception as e:
        logger.error(f"Error deleting memory: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to delete memory: {str(e)}")

@app.post("/memory/confirm/{memory_id}")
async def confirm_memory(
    memory_id: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Confirm a memory is accurate (increase confidence)."""
    try:
        uid = current_user.get("uid")
        memory = db.query(UserMemory).filter(
            UserMemory.id == memory_id,
            UserMemory.user_id == uid
        ).first()
        
        if not memory:
            raise HTTPException(status_code=404, detail="Memory not found")
        
        memory.confidence = min(1.0, memory.confidence + 0.2)
        memory.last_updated = datetime.utcnow()
        
        # Log interaction
        interaction = MemoryInteraction(
            user_id=uid,
            memory_id=memory_id,
            interaction_type='confirmed',
            context="User confirmed memory accuracy"
        )
        db.add(interaction)
        db.commit()
        
        return {"message": "Memory confirmed", "memory_id": memory_id, "new_confidence": memory.confidence}
    except Exception as e:
        logger.error(f"Error confirming memory: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to confirm memory: {str(e)}")

@app.post("/memory/deny/{memory_id}")
async def deny_memory(
    memory_id: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Deny a memory is accurate (decrease confidence or delete)."""
    try:
        uid = current_user.get("uid")
        memory = db.query(UserMemory).filter(
            UserMemory.id == memory_id,
            UserMemory.user_id == uid
        ).first()
        
        if not memory:
            raise HTTPException(status_code=404, detail="Memory not found")
        
        # If confidence is low, delete the memory; otherwise decrease confidence
        if memory.confidence <= 0.3:
            memory.is_active = False
            action = "deleted"
        else:
            memory.confidence = max(0.0, memory.confidence - 0.3)
            action = "confidence_decreased"
        
        memory.last_updated = datetime.utcnow()
        
        # Log interaction
        interaction = MemoryInteraction(
            user_id=uid,
            memory_id=memory_id,
            interaction_type='denied',
            context="User denied memory accuracy"
        )
        db.add(interaction)
        db.commit()
        
        return {"message": f"Memory {action}", "memory_id": memory_id, "new_confidence": memory.confidence}
    except Exception as e:
        logger.error(f"Error denying memory: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to deny memory: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
