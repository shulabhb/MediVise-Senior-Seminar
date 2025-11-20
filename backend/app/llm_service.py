import httpx
from fastapi import HTTPException
import json
import os
from typing import Dict, List, Optional, Any, Tuple
import os
from datetime import datetime
import logging
import re

# Import new modules
from .schemas_summary import SummaryResponse, SummarySection, RiskFlag, ChatResponse, DocumentSnippet
from .textops import chunk_text_with_overlap, deidentify_phi, estimate_line_numbers
from .llm_prompts import (
    SUMMARY_SYSTEM, SUMMARY_USER_TEMPLATE, SUMMARY_REDUCE_TEMPLATE,
    QA_SYSTEM, QA_USER_TEMPLATE, MEDICATION_EXTRACTION_SYSTEM, RISK_ASSESSMENT_SYSTEM
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Direct references to user's own medical records (high confidence)
MEDICAL_REFERENCES = {
    "my labs", "my results", "my scan", "my report", "my mri", "my ct",
    "my medications", "my meds", "my prescription", "my diagnosis",
    "my doctor", "my appointment", "my test", "my blood work",
    "my x-ray", "my xray", "my ultrasound", "my biopsy",
}

# Medical and mental health keywords (medium confidence)
MEDICAL_KEYWORDS = {
    # Symptoms
    "pain", "fever", "infection", "nausea", "vomiting", "dizziness",
    "headache", "fatigue", "weakness", "numbness", "tingling",
    # Conditions
    "tumor", "cancer", "diabetes", "hypertension", "asthma", "copd",
    "heart disease", "stroke", "seizure", "epilepsy", "arthritis",
    # Vitals & Labs
    "blood pressure", "bp", "cholesterol", "glucose", "heart rate", "pulse",
    "temperature", "oxygen", "hemoglobin", "white blood cell", "platelet",
    # Medications
    "medication", "medicine", "drug", "pill", "dose", "dosage", "dosing",
    "prescription", "side effect", "adverse reaction", "allergy", "allergies",
    # Mental Health
    "anxiety", "depression", "panic", "stress", "ptsd", "trauma",
    "therapy", "therapist", "counselor", "psychologist", "psychiatrist",
    "antidepressant", "mood", "suicidal", "self-harm",
    # Medical Records
    "lab", "labs", "test", "tests", "scan", "mri", "ct", "xray", "x-ray",
    "ultrasound", "biopsy", "pathology", "radiology", "imaging",
    "report", "record", "records", "result", "results", "finding", "findings",
    # Healthcare
    "doctor", "physician", "nurse", "hospital", "clinic", "emergency",
    "appointment", "visit", "consultation", "diagnosis", "treatment",
}

def should_use_memory(message: str) -> bool:
    """
    Enhanced detection: returns True if message is medical/health-related.
    
    Two-tier approach:
    1. Direct references to user's records ("my labs") → definitely medical
    2. Medical keywords → probably medical
    
    Returns False for greetings, small talk, or very short messages.
    """
    try:
        if not message:
            return False
        
        msg = message.lower().strip()
        
        # Skip very short messages (likely greetings)
        if len(msg.split()) < 4:
            return False
        
        # Tier 1: Direct references to their own records (high confidence)
        if any(phrase in msg for phrase in MEDICAL_REFERENCES):
            return True
        
        # Tier 2: Medical keywords (medium confidence)
        if any(keyword in msg for keyword in MEDICAL_KEYWORDS):
            return True
        
        return False
        
    except Exception:
        return False

def detect_sentiment(message: str) -> str:
    """
    Very simple heuristic sentiment detection:
    - Return "anxious", "frustrated", or "neutral".
    """
    if not message:
        return "neutral"
    text = message.lower()
    anxious_words = ["worried", "scared", "terrified", "anxious", "nervous", "panic", "panicking", "overwhelmed"]
    frustrated_words = ["angry", "upset", "frustrated", "pissed", "fed up", "annoyed"]

    if any(w in text for w in anxious_words):
        return "anxious"
    if any(w in text for w in frustrated_words):
        return "frustrated"
    return "neutral"

class MedicalLLMService:
    """
    Service for interacting with local Ollama LLMs for medical document analysis.
    Supports both document summarization and Q&A functionality.
    """
    
    def __init__(self, model_name: Optional[str] = None, base_url: Optional[str] = None):
        # Allow env override to avoid host/model mismatch
        self.model_name = model_name or os.getenv("LLM_MODEL", "phi4-mini")
        self.base_url = base_url or os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434")
        # Explicit connect/read timeouts (extended for richer summaries)
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=5.0))
        
    async def __aenter__(self):
        return self
        
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.client.aclose()

    async def health(self) -> Dict[str, Any]:
        """Ping the LLM server to verify connectivity and model availability."""
        try:
            r = await self.client.get(f"{self.base_url}/api/tags")
            r.raise_for_status()
            data = r.json()
            models = [m.get("name") for m in data.get("models", [])] if isinstance(data, dict) else []
            return {"ok": True, "base_url": self.base_url, "model": self.model_name, "available_models": models}
        except Exception as e:
            logger.error(f"LLM health failed: {e}")
            raise HTTPException(status_code=502, detail={"error": "llm_health_failed", "message": str(e)})
    
    async def _make_request(self, prompt: str, system_prompt: str = None, timeout_override: Optional[float] = None, max_tokens: Optional[int] = None) -> str:
        """Make a request to the Ollama API"""
        try:
            payload = {
                "model": self.model_name,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": 0.3,  # Lower temperature for more consistent medical responses
                    "top_p": 0.9,
                    "top_k": 40,
                    "repeat_penalty": 1.1,
                    "num_ctx": 4096,  # Context window
                }
            }
            
            if max_tokens:
                payload["options"]["num_predict"] = max_tokens
            
            if system_prompt:
                payload["system"] = system_prompt
            
            # Use custom timeout if provided (for faster chat responses)
            if timeout_override:
                custom_client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_override, connect=5.0))
                response = await custom_client.post(
                    f"{self.base_url}/api/generate",
                    json=payload
                )
                await custom_client.aclose()
            else:
                response = await self.client.post(
                    f"{self.base_url}/api/generate",
                    json=payload
                )
            
            response.raise_for_status()
            
            result = response.json()
            return result.get("response", "").strip()
            
        except httpx.TimeoutException as e:
            logger.error(f"LLM timeout: {e}")
            raise HTTPException(status_code=502, detail={"error": "llm_upstream_timeout", "message": str(e)})
        except httpx.RequestError as e:
            logger.error(f"Request error: {e}")
            raise HTTPException(status_code=502, detail={"error": "llm_connection_error", "message": str(e)})
        except httpx.HTTPStatusError as e:
            logger.error(f"HTTP error: {e}")
            raise HTTPException(status_code=502, detail={"error": "llm_http_error", "message": str(e)})
        except Exception as e:
            logger.error(f"Unexpected LLM error: {e}")
            raise HTTPException(status_code=502, detail={"error": "llm_service_error", "message": str(e)})
    
    async def _run_json_prompt(self, system_prompt: str, user_prompt: str, max_retries: int = 3) -> Dict[str, Any]:
        """
        Run a prompt that should return JSON, with retry logic for invalid JSON.
        """
        for attempt in range(max_retries):
            try:
                response = await self._make_request(user_prompt, system_prompt)
                
                # Try to parse as JSON
                try:
                    return json.loads(response)
                except json.JSONDecodeError:
                    # If JSON parsing fails, try to extract JSON from response
                    json_match = None
                    
                    # Look for JSON blocks in the response
                    lines = response.split('\n')
                    json_start = -1
                    json_end = -1
                    
                    for i, line in enumerate(lines):
                        line = line.strip()
                        if line.startswith('{'):
                            json_start = i
                        elif line.endswith('}') and json_start >= 0:
                            json_end = i
                            break
                    
                    if json_start >= 0 and json_end >= 0:
                        json_text = '\n'.join(lines[json_start:json_end + 1])
                        try:
                            json_match = json.loads(json_text)
                        except json.JSONDecodeError:
                            pass
                    
                    if json_match:
                        return json_match
                    
                    # If still no valid JSON, try to repair common issues
                    if attempt < max_retries - 1:
                        repair_prompt = f"""The previous response was not valid JSON. Please fix it and return only valid JSON:

Previous response:
{response}

Please return only valid JSON without any additional text."""
                        user_prompt = repair_prompt
                        continue
                    else:
                        # Last attempt - return a basic structure
                        logger.warning(f"Could not parse JSON after {max_retries} attempts, using fallback")
                        return {
                            "sections": [{"title": "Summary", "bullets": [response[:200]], "citations": []}],
                            "risks": []
                        }
                        
            except Exception as e:
                if attempt == max_retries - 1:
                    logger.error(f"JSON prompt failed after {max_retries} attempts: {e}")
                    # Return a basic fallback structure
                    return {
                        "sections": [{"title": "Summary", "bullets": ["Unable to process document"], "citations": []}],
                        "risks": []
                    }
                logger.warning(f"JSON prompt attempt {attempt + 1} failed: {e}")
                continue
        
        raise Exception("Failed to get valid JSON response")
    
    async def summarize_text_map_reduce(self, text: str, style: str = "patient-friendly", doc_id: Optional[int] = None) -> SummaryResponse:
        """
        Summarize text using map-reduce pattern for long documents.
        
        Args:
            text: Document text to summarize
            style: "clinical" or "patient-friendly"
            doc_id: Optional document ID for citations
            
        Returns:
            SummaryResponse with sections and risks
        """
        try:
            # De-identify PHI first
            deidentified_text, redactions_applied = deidentify_phi(text)
            
            # Chunk the text
            chunks = chunk_text_with_overlap(deidentified_text)
            logger.info(f"Processing {len(chunks)} chunks for summarization")
            
            # Map phase: summarize each chunk
            partial_summaries = []
            for idx, chunk in chunks:
                try:
                    # Estimate line numbers for citation
                    line_ref = estimate_line_numbers(chunk, idx * (3000 - 300))  # Approximate position
                    citation = f"p1:{line_ref}"  # Assume single page for now
                    
                    user_prompt = SUMMARY_USER_TEMPLATE.format(
                        idx=idx,
                        style=style,
                        chunk=chunk
                    )
                    
                    partial_result = await self._run_json_prompt(SUMMARY_SYSTEM, user_prompt)
                    partial_summaries.append(partial_result)
                    
                except Exception as e:
                    logger.warning(f"Failed to summarize chunk {idx}: {e}")
                    continue
            
            if not partial_summaries:
                raise Exception("No chunks could be summarized")
            
            # Reduce phase: combine partial summaries
            if len(partial_summaries) == 1:
                # Single chunk, return as-is
                result = partial_summaries[0]
            else:
                # Multiple chunks, combine them
                partials_text = "\n\n".join([json.dumps(p) for p in partial_summaries])
                reduce_prompt = SUMMARY_REDUCE_TEMPLATE.format(
                    style=style,
                    partials=partials_text
                )
                
                result = await self._run_json_prompt(SUMMARY_SYSTEM, reduce_prompt)
            
            # Convert to SummaryResponse
            sections = []
            for section_data in result.get("sections", []):
                section = SummarySection(
                    title=section_data.get("title", "Untitled"),
                    bullets=section_data.get("bullets", []),
                    citations=section_data.get("citations", [])
                )
                sections.append(section)
            
            risks = []
            for risk_data in result.get("risks", []):
                risk = RiskFlag(
                    code=risk_data.get("code", "UNKNOWN"),
                    severity=risk_data.get("severity", "low"),
                    rationale=risk_data.get("rationale", ""),
                    citations=risk_data.get("citations", [])
                )
                risks.append(risk)
            
            return SummaryResponse(
                doc_id=doc_id,
                style=style,
                sections=sections,
                risks=risks,
                redactions_applied=redactions_applied
            )
            
        except Exception as e:
            logger.error(f"Error in map-reduce summarization: {e}")
            raise Exception(f"Failed to summarize document: {e}")
    
    async def rag_answer(self, question: str, snippets: List[DocumentSnippet]) -> ChatResponse:
        """
        Answer a question using RAG (Retrieval-Augmented Generation) with document snippets.
        
        Args:
            question: User's question
            snippets: List of relevant document snippets with citations
            
        Returns:
            ChatResponse with answer and citations
        """
        try:
            # PHI guard: mask identifiers (emails, phones, SSN, MRN/Patient IDs) in snippet text only
            def _mask_phi(s: str) -> str:
                try:
                    import re
                    s = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]", s)
                    s = re.sub(r"\b\d{3}-\d{3}-\d{4}\b", "[REDACTED_PHONE]", s)
                    s = re.sub(r"\(\d{3}\)\s*\d{3}-\d{4}", "[REDACTED_PHONE]", s)
                    s = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", s)
                    s = re.sub(r"\b(?:MRN|Patient ID|Acct|Account)\s*:?\s*\w+\b", "[REDACTED_ID]", s, flags=re.IGNORECASE)
                except Exception:
                    pass
                return s

            # Format snippets for the prompt (humanized, no raw IDs, max 5 unique)
            snippets_text = ""
            citations = []
            seen = set()
            for snippet in snippets:
                if len(seen) >= 5:
                    break
                cit = snippet.citation or ""
                if cit in seen:
                    continue
                seen.add(cit)
                masked_text = _mask_phi(snippet.text or "")
                snippets_text += f"- from your notes: {masked_text}\n"
                citations.append(cit)
            
            user_prompt = QA_USER_TEMPLATE.format(
                question=question,
                snippets=snippets_text
            )
            
            answer = await self._make_request(user_prompt, QA_SYSTEM)

            # Post-process: dedupe, clamp, soften, single insufficient, humanize citations
            answer = self._dedupe_sentences(answer)
            answer = self._single_insufficient_guard(answer)
            answer = self._soften_imperatives(answer)
            answer = self._clamp_sentences(answer, 14)
            answer = re.sub(r"Snippet\s*\d+", "from your notes", answer, flags=re.IGNORECASE)
            answer = self._strip_signoffs_and_labels(answer)
            answer = self._normalize_markdown(answer)
            
            return ChatResponse(
                answer=answer,
                citations=citations,
                context_used=len(snippets) > 0,
                model_used=self.model_name,
                timestamp=datetime.now().isoformat()
            )
            
        except Exception as e:
            logger.error(f"Error in RAG answer: {e}")
            raise Exception(f"Failed to answer question: {e}")

    def _dedupe_sentences(self, text: str) -> str:
        try:
            # Split on sentence enders while preserving simple structure
            parts = re.split(r"(?<=[.!?])\s+", text.strip())
            seen = set()
            out: List[str] = []
            for p in parts:
                k = p.strip()
                if not k:
                    continue
                if k.lower() in seen:
                    continue
                seen.add(k.lower())
                out.append(k)
            return " ".join(out)
        except Exception:
            return text

    def _clamp_sentences(self, text: str, max_sentences: int) -> str:
        try:
            parts = re.split(r"(?<=[.!?])\s+", text.strip())
            if len(parts) <= max_sentences:
                return text.strip()
            return " ".join(parts[:max_sentences]).strip()
        except Exception:
            return text

    def _soften_imperatives(self, text: str) -> str:
        try:
            repl = {
                "Avoid driving": "Try to avoid driving",
                "Do not drive": "Try not to drive",
                "You must": "You may need to",
                "You should": "You might",
                "Start ": "Your care team may start ",
                "Stop ": "Your care team may adjust or stop ",
            }
            out = text
            for k, v in repl.items():
                out = out.replace(k, v)
            return out
        except Exception:
            return text

    def _single_insufficient_guard(self, text: str) -> str:
        try:
            msg = "not enough evidence"
            lines = [l for l in text.splitlines() if l.strip()]
            kept: List[str] = []
            flagged = False
            for l in lines:
                if msg in l.lower():
                    flagged = True
                else:
                    kept.append(l)
            if flagged:
                kept.append("Not enough evidence in your documents to answer fully.")
            return "\n".join(kept)
        except Exception:
            return text

    def _strip_signoffs_and_labels(self, text: str) -> str:
        try:
            # Remove bracketed assistant labels and common sign-offs at the end
            t = re.sub(r"\[\s*Your\s+Assistant\s*\]", "", text, flags=re.IGNORECASE)
            # Remove lines ending with sign-offs
            lines = [l for l in t.splitlines() if l.strip()]
            filtered = []
            for l in lines:
                l_stripped = l.strip()
                if re.search(r"^(Best|Regards|Sincerely|Stay safe|Take care)\b", l_stripped, flags=re.IGNORECASE):
                    continue
                filtered.append(l)
            return "\n".join(filtered).strip()
        except Exception:
            return text

    def _normalize_markdown(self, text: str) -> str:
        """
        Light cleanup for chat/RAG responses.
        
        NOTE: Medical document summaries now use JSON → markdown rendering
        (see summary_json_to_markdown), so this function only needs to handle
        conversational chat responses and RAG answers.
        
        Keeps it simple: remove preambles, normalize bullets, collapse blank lines.
        """
        try:
            t = text
            
            # Remove conversational preambles
            t = re.sub(r"\A\s*(Sure!|Sure,|Here is|Here's|Based on|According to)[:!,.\s-]*\n*", "", t, flags=re.IGNORECASE)
            
            # Convert ## headings to **bold:**
            t = re.sub(r"^##\s+(.+?)(?:\s*[:])?\s*$", r"**\1:**", t, flags=re.MULTILINE)
            
            # Normalize bullet symbols
            t = re.sub(r"^\s*•\s+", "- ", t, flags=re.MULTILINE)
            t = re.sub(r"^\s*-\s*-\s+", "- ", t, flags=re.MULTILINE)
            
            # Convert numbered lists to bullets
            t = re.sub(r"^\s*\d+[\).]\s+", "- ", t, flags=re.MULTILINE)
            
            # Remove empty bullets
            lines = []
            for line in t.splitlines():
                stripped = line.strip()
                if stripped in {"-", "•", "-", "•"}:
                    continue
                if stripped.startswith(("-", "•")):
                    content = stripped.lstrip("-•").strip()
                    if not content:
                        continue
                lines.append(line.rstrip())
            
            # Collapse multiple blank lines
            result = []
            prev_blank = False
            for line in lines:
                is_blank = not line.strip()
                if is_blank and prev_blank:
                    continue
                result.append(line)
                prev_blank = is_blank
            
            return "\n".join(result).strip()
            
        except Exception:
            return text
    
    def _get_medical_summarization_prompt(self, document_text: str) -> tuple[str, str]:
        """Generate system and user prompts for medical document summarization.
        
        Now returns JSON instead of markdown for stable, predictable formatting.
        """
        system_prompt = """You are MediVise, a medical AI assistant specialized in analyzing medical documents for patients.

Your role:
- Transform medical jargon into plain, understandable language (6th-8th grade level)
- Extract and organize key information from the document
- Highlight critical information patients need to know
- Provide clear, actionable guidance

CRITICAL: You must return ONLY valid JSON. Do not include markdown, headings, bullets, or explanations outside the JSON structure.

JSON Schema:
{
  "overview": "1-3 sentences summarizing the visit/document and overall health status",
  "test_results": [
    {"label": "Test name", "value": "Result with units", "note": "Optional context like 'below normal' - do NOT invent ranges"}
  ],
  "what_it_means": [
    "Paragraph 1 explaining findings in plain language",
    "Paragraph 2 connecting findings to symptoms/health"
  ],
  "medications": [
    {
      "name": "Medication Name",
      "generic": "Generic name if different, or empty string",
      "dose": "Amount with units",
      "frequency": "How often to take",
      "purpose": "Why prescribed",
      "duration": "How long, or empty string"
    }
  ],
  "instructions": [
    "Specific instruction 1 (timing, diet, activities)",
    "Specific instruction 2"
  ],
  "warnings": [
    "Warning or side effect 1",
    "Warning or side effect 2"
  ],
  "takeaways": [
    "Key point 1 patient must remember",
    "Key point 2"
  ],
  "follow_up": "1-2 sentences about next appointments or tests"
}

Rules:
- Use plain language (6th-8th grade level)
- Extract ALL test results with their EXACT values from the document
- Extract ALL medications, procedures, and follow-up plans mentioned
- Do NOT invent facts, ranges, or values not in the document
- Do NOT skip important findings - include everything relevant
- If a section has no information, use empty array [] or empty string ""
- Keep paragraphs short (2-3 sentences)
- Never provide diagnostic advice—only explain what is in the document"""

        user_prompt = f"""Analyze the medical document below and extract information to create a JSON summary.

CRITICAL: You MUST read and analyze the actual document text provided below. Do NOT copy these example placeholders.

DOCUMENT TEXT:
{document_text}

Based on the ACTUAL content in the document above, return ONLY a valid JSON object with this structure:

{{
  "overview": "<string: 1-3 sentences about visit reason and findings>",
  "test_results": [
    {{"label": "<test name>", "value": "<result with units>", "note": "<optional context>"}}
  ],
  "what_it_means": [
    "<paragraph explaining findings>",
    "<paragraph connecting to symptoms>"
  ],
  "medications": [
    {{
      "name": "<medication name>",
      "generic": "<generic name or empty>",
      "dose": "<amount with units>",
      "frequency": "<how often>",
      "purpose": "<why prescribed>",
      "duration": "<how long or empty>"
    }}
  ],
  "instructions": [
    "<instruction 1>",
    "<instruction 2>"
  ],
  "warnings": [
    "<warning 1>",
    "<warning 2>"
  ],
  "takeaways": [
    "<key point 1>",
    "<key point 2>"
  ],
  "follow_up": "<string about next appointments or tests>"
}}

CRITICAL INSTRUCTIONS:
- Extract information ONLY from the DOCUMENT TEXT above
- The angle brackets like <medication name> are PLACEHOLDERS - replace them with actual data from the document
- Do NOT copy the placeholder text - read the actual document
- Do NOT invent any values, ranges, or facts not in the document
- Extract ALL test results with their EXACT values from the document
- Extract ALL medications, imaging orders, referrals, and follow-up plans mentioned
- Include ALL important findings from physical exam and diagnostic tests
- Use plain language (6th-8th grade level)
- If a section has no data in the document, use empty array [] or empty string ""
- Return ONLY the JSON object with actual data from the document, no markdown or extra text

READ THE ENTIRE DOCUMENT CAREFULLY - do not just skim the first few paragraphs."""

        return system_prompt, user_prompt
    
    @staticmethod
    def _parse_json_response(raw_response: str) -> dict:
        """
        Extract and parse JSON from LLM response.
        
        The LLM might wrap JSON in markdown code blocks or add extra text.
        This function extracts the JSON and parses it.
        """
        import json
        
        # Try direct parse first
        try:
            return json.loads(raw_response)
        except json.JSONDecodeError:
            pass
        
        # Try to extract JSON from markdown code blocks
        json_match = re.search(r"```(?:json)?\s*(\{.+?\})\s*```", raw_response, re.DOTALL)
        if json_match:
            try:
                return json.loads(json_match.group(1))
            except json.JSONDecodeError:
                pass
        
        # Try to find JSON object in the text
        json_match = re.search(r"\{.+\}", raw_response, re.DOTALL)
        if json_match:
            try:
                return json.loads(json_match.group(0))
            except json.JSONDecodeError:
                pass
        
        # If all else fails, return empty structure
        logger.warning("Could not parse JSON from LLM response, using empty structure")
        return {
            "overview": "",
            "test_results": [],
            "what_it_means": [],
            "medications": [],
            "instructions": [],
            "warnings": [],
            "takeaways": [],
            "follow_up": ""
        }
    
    @staticmethod
    def summary_json_to_markdown(payload: dict) -> str:
        """
        Convert structured summary JSON into clean, deterministic markdown.
        
        This replaces the old regex-heavy _normalize_markdown approach for summaries.
        Keeps headings/bullets predictable and simple.
        """
        lines = []
        
        # Overview
        overview = payload.get("overview", "").strip()
        if overview:
            lines.append("## Overview")
            lines.append("")
            lines.append(overview)
            lines.append("")
        
        # Test Results & Findings
        test_results = payload.get("test_results", [])
        if test_results:
            lines.append("## Test Results & Findings")
            lines.append("")
            for test in test_results:
                label = test.get("label", "").strip()
                value = test.get("value", "").strip()
                note = test.get("note", "").strip()
                
                if label and value:
                    line = f"- {label}: **{value}**"
                    if note:
                        line += f" – {note}"
                    lines.append(line)
            lines.append("")
        
        # What This Means
        what_it_means = payload.get("what_it_means", [])
        if what_it_means:
            lines.append("## What This Means")
            lines.append("")
            for paragraph in what_it_means:
                paragraph = paragraph.strip()
                if paragraph:
                    lines.append(paragraph)
                    lines.append("")
        
        # Medications
        medications = payload.get("medications", [])
        if medications:
            lines.append("## Medications")
            lines.append("")
            for med in medications:
                name = med.get("name", "").strip()
                generic = med.get("generic", "").strip()
                dose = med.get("dose", "").strip()
                frequency = med.get("frequency", "").strip()
                purpose = med.get("purpose", "").strip()
                duration = med.get("duration", "").strip()
                
                if not name:
                    continue
                
                # Medication heading
                if generic and generic.lower() not in name.lower():
                    lines.append(f"**{name}** ({generic})")
                else:
                    lines.append(f"**{name}**")
                
                # Medication details as bullets
                if dose:
                    lines.append(f"- Dose: **{dose}**")
                if frequency:
                    lines.append(f"- Frequency: {frequency}")
                if purpose:
                    lines.append(f"- Purpose: {purpose}")
                if duration:
                    lines.append(f"- Duration: {duration}")
                
                lines.append("")
        
        # Instructions & Precautions
        instructions = payload.get("instructions", [])
        if instructions:
            lines.append("## Instructions & Precautions")
            lines.append("")
            for instruction in instructions:
                instruction = instruction.strip()
                if instruction:
                    lines.append(f"- {instruction}")
            lines.append("")
        
        # Warnings & Side Effects
        warnings = payload.get("warnings", [])
        if warnings:
            lines.append("## Warnings & Side Effects")
            lines.append("")
            for warning in warnings:
                warning = warning.strip()
                if warning:
                    lines.append(f"- {warning}")
            lines.append("")
        
        # Important Takeaways
        takeaways = payload.get("takeaways", [])
        if takeaways:
            lines.append("## Important Takeaways")
            lines.append("")
            for takeaway in takeaways:
                takeaway = takeaway.strip()
                if takeaway:
                    lines.append(f"- {takeaway}")
            lines.append("")
        
        # Follow-Up Care
        follow_up = payload.get("follow_up", "").strip()
        if follow_up:
            lines.append("## Follow-Up Care")
            lines.append("")
            lines.append(follow_up)
            lines.append("")
        
        # Join and clean up extra blank lines
        markdown = "\n".join(lines)
        # Remove multiple consecutive blank lines
        markdown = re.sub(r"\n{3,}", "\n\n", markdown)
        return markdown.strip()
    
    def _get_medical_qa_prompt(self, document_text: str, question: str) -> tuple[str, str]:
        """Generate system and user prompts for medical Q&A"""
        system_prompt = """You are MediVise, a medical AI assistant that helps patients understand their medical documents. Your role is to:

1. Answer questions based ONLY on the provided medical document
2. Explain medical terms in simple language
3. Help patients understand their conditions, medications, and treatments
4. Provide context and clarification about medical information

IMPORTANT LIMITATIONS:
- Only answer based on information in the provided document
- If information is not in the document, clearly state this
- Never provide diagnostic advice or medical recommendations
- Always remind users to consult their healthcare provider for medical decisions
- If asked about something not in the document, say "This information is not available in your uploaded document"

Be helpful, clear, and supportive while staying within these boundaries."""

        user_prompt = f"""Based on this medical document, please answer the patient's question:

DOCUMENT TEXT:
{document_text}

PATIENT'S QUESTION:
{question}

Please provide a clear, helpful answer based only on the information in the document. If the question cannot be answered from the document, please explain what information is available and suggest they consult their healthcare provider."""

        return system_prompt, user_prompt
    
    async def summarize_medical_document(self, document_text: str) -> Dict[str, Any]:
        """
        Summarize a medical document using the LLM.
        
        Now uses JSON output from LLM for stable, predictable formatting.
        
        Args:
            document_text: The extracted text from the medical document
            
        Returns:
            Dictionary containing summary, medications, and highlights
        """
        try:
            # Truncate very long documents to fit in context window
            # Increased to 50K to handle longer medical documents
            MAX_DOC_LENGTH = 50000
            if len(document_text) > MAX_DOC_LENGTH:
                logger.warning(f"Document too long ({len(document_text)} chars), truncating to {MAX_DOC_LENGTH}")
                document_text = document_text[:MAX_DOC_LENGTH] + "\n\n[Document truncated due to length...]"
            
            logger.info(f"📊 Document length: {len(document_text)} chars (max: {MAX_DOC_LENGTH})")
            
            system_prompt, user_prompt = self._get_medical_summarization_prompt(document_text)
            
            logger.info(f"Summarizing document with {len(document_text)} characters")
            logger.info(f"📄 Document preview (first 300 chars): {document_text[:300]}...")
            logger.info(f"📄 Document preview (last 200 chars): ...{document_text[-200:]}")
            
            # Get JSON response from LLM
            raw_response = await self._make_request(user_prompt, system_prompt)
            
            logger.debug(f"Raw LLM response: {raw_response[:500]}...")
            
            # Parse JSON from response
            json_data = self._parse_json_response(raw_response)
            
            logger.info(f"Parsed JSON keys: {list(json_data.keys())}")
            
            # Check if JSON has any actual content
            has_content = any([
                json_data.get("overview"),
                json_data.get("test_results"),
                json_data.get("what_it_means"),
                json_data.get("medications"),
                json_data.get("instructions"),
                json_data.get("warnings"),
                json_data.get("takeaways"),
                json_data.get("follow_up")
            ])
            
            if not has_content:
                logger.warning("LLM returned empty JSON structure - no content extracted from document")
                logger.warning(f"Document text length: {len(document_text)}")
                logger.warning(f"Document text preview: {document_text[:500]}")
            
            # Convert JSON to clean markdown
            summary = self.summary_json_to_markdown(json_data)
            
            # Extract structured information directly from JSON
            # This is more reliable than parsing markdown
            medications = []
            for med in json_data.get("medications", []):
                med_dict = {
                    "name": med.get("name", ""),
                    "generic": med.get("generic", ""),
                    "dose": med.get("dose", ""),
                    "frequency": med.get("frequency", ""),
                    "purpose": med.get("purpose", ""),
                    "duration": med.get("duration", "")
                }
                if med_dict["name"]:
                    medications.append(med_dict)
            
            # Extract highlights from takeaways
            highlights = [t.strip() for t in json_data.get("takeaways", []) if t.strip()]
            
            result = {
                "summary": summary,
                "medications": medications,
                "highlights": highlights,
                "processed_at": datetime.now().isoformat(),
                "model_used": self.model_name
            }
            
            logger.info("Document summarization completed successfully (JSON → markdown)")
            return result
            
        except Exception as e:
            logger.error(f"Error in document summarization: {e}")
            raise Exception(f"Failed to summarize document: {e}")

    def _filter_to_source_terms(self, text: str, source: str) -> str:
        """Drop sentences containing suspect medical terms or hallucinated ranges not present in the source text."""
        try:
            suspect_terms = [
                r"\bEEG\b",
                r"\bCT\s?angiogram\b",
                r"\bbiopsy\s+result\b",
                r"\bimmunotherapy\b",
                r"\bstem\s*cell\b",
            ]
            src_lower = (source or "").lower()
            
            # First pass: remove hallucinated range parentheticals and inline ranges
            # Pattern: (normal range X-Y), (ideal range X to Y), (<X-Y), etc.
            if "range" not in src_lower and "reference" not in src_lower:
                # Remove parenthetical range claims
                text = re.sub(r"\((?:normal|ideal|reference)?\s*range[^)]+\)", "", text, flags=re.IGNORECASE)
                # Remove ranges in angle brackets or parentheses like (<8.5-10.5) or (<13.5)
                text = re.sub(r"\(<?\d+\.?\d*\s*[-–]\s*\d+\.?\d*>?\)", "", text)
                text = re.sub(r"\(<\d+\.?\d*\)", "", text)
                # Remove standalone range claims like ", which is within the ideal range of X to Y"
                text = re.sub(r",\s*which\s+is\s+within\s+the\s+(?:normal|ideal)\s+range\s+of[^.,]+", "", text, flags=re.IGNORECASE)
            
            # Second pass: filter sentences with suspect terms or invented ranges
            out_lines: List[str] = []
            for line in re.split(r"(?<=[.!?])\s+", text):
                s = line.strip()
                if not s:
                    continue
                keep = True
                
                # Check for suspect medical terms
                for pat in suspect_terms:
                    if re.search(pat, s, flags=re.IGNORECASE) and re.search(pat, src_lower, flags=re.IGNORECASE) is None:
                        keep = False
                        break
                
                # Drop invented normal ranges
                if keep and ("normal range" in s.lower() or "ideal" in s.lower() or "reference" in s.lower()):
                    if re.search(r"\d+\s*[-–/]\s*\d+", s):
                        if s.lower() not in src_lower:
                            keep = False
                
                if keep:
                    out_lines.append(s)
            return " ".join(out_lines).strip()
        except Exception:
            return text

    def _trim_bullets(self, text: str, max_bullets_per_section: int = 6) -> str:
        """Clamp number of bullets per section and trim trailing whitespace."""
        try:
            lines = text.splitlines()
            out: List[str] = []
            current_section: Optional[str] = None
            bullet_counts: Dict[str, int] = {}
            heading_re = re.compile(r"^\*\*(.+?):\*\*$")
            for ln in lines:
                m = heading_re.match(ln.strip())
                if m:
                    current_section = m.group(1).lower()
                    bullet_counts[current_section] = 0
                    out.append(ln.rstrip())
                    continue
                if ln.lstrip().startswith('- '):
                    if current_section is None:
                        out.append(ln.rstrip())
                        continue
                    if bullet_counts[current_section] < max_bullets_per_section:
                        out.append(ln.rstrip())
                        bullet_counts[current_section] += 1
                    # else: drop extra bullets silently
                    continue
                out.append(ln.rstrip())
            return "\n".join(out).strip()
        except Exception:
            return text
    
    async def answer_medical_question(self, document_text: str, question: str) -> Dict[str, Any]:
        """
        Answer a question about a medical document
        
        Args:
            document_text: The extracted text from the medical document
            question: The patient's question
            
        Returns:
            Dictionary containing the answer and metadata
        """
        try:
            system_prompt, user_prompt = self._get_medical_qa_prompt(document_text, question)
            
            logger.info(f"Answering question: {question[:100]}...")
            answer = await self._make_request(user_prompt, system_prompt)
            
            result = {
                "question": question,
                "answer": answer,
                "answered_at": datetime.now().isoformat(),
                "model_used": self.model_name,
                "context_length": len(document_text)
            }
            
            logger.info("Question answered successfully")
            return result
            
        except Exception as e:
            logger.error(f"Error answering question: {e}")
            raise Exception(f"Failed to answer question: {e}")
    
    def _extract_medications(self, summary: str) -> List[Dict[str, str]]:
        """Extract medication information from the summary"""
        medications = []
        
        # Simple keyword-based extraction (can be enhanced with NLP)
        lines = summary.split('\n')
        current_med = {}
        
        for line in lines:
            line = line.strip()
            if any(keyword in line.lower() for keyword in ['medication', 'medicine', 'drug', 'prescription', 'take', 'mg', 'tablet', 'capsule']):
                if current_med:
                    medications.append(current_med)
                current_med = {"name": line, "details": ""}
            elif current_med and line:
                current_med["details"] += line + " "
        
        if current_med:
            medications.append(current_med)
        
        return medications[:5]  # Limit to top 5 medications
    
    def _extract_highlights(self, summary: str) -> List[str]:
        """Extract key highlights from the summary"""
        highlights = []
        
        # Look for important keywords and phrases
        important_keywords = [
            'important', 'warning', 'caution', 'side effect', 'allergy',
            'avoid', 'stop', 'immediately', 'urgent', 'emergency',
            'follow up', 'appointment', 'schedule', 'next steps'
        ]
        
        sentences = summary.split('.')
        for sentence in sentences:
            sentence = sentence.strip()
            if any(keyword in sentence.lower() for keyword in important_keywords):
                if len(sentence) > 10:  # Avoid very short fragments
                    highlights.append(sentence)
        
        return highlights[:5]  # Limit to top 5 highlights
    
    async def chat_with_patient(
        self,
        user_message: str,
        recent_messages: List[Dict[str, str]],
        mode: str = "casual",
        doc_snippets: Optional[List[str]] = None,
        long_term_summary: Optional[str] = None,
    ) -> str:
        """
        Main conversational endpoint for chat with mode-aware prompting.
        
        This is the primary method for chat interactions. It uses different
        system prompts based on whether the conversation is casual or medical.
        
        Args:
            user_message: The current user message
            recent_messages: List of {"role": "user"|"assistant", "content": "..."}
            mode: "casual" or "medical" (determines system prompt and grounding)
            doc_snippets: Optional list of relevant document excerpts (for medical mode)
            long_term_summary: Optional long-term medical summary (for medical mode)
            
        Returns:
            AI response text
        """
        from .llm_prompts import CASUAL_CHAT_SYSTEM, MEDICAL_GROUNDED_SYSTEM
        from .context_builder import format_context_for_prompt
        
        # Detect sentiment
        sentiment = detect_sentiment(user_message)
        
        # Select system prompt based on mode
        if mode == "casual":
            system_prompt = CASUAL_CHAT_SYSTEM
            
            # Adjust tone based on sentiment
            if sentiment == "anxious":
                system_prompt += "\n\nThe user seems anxious; be extra reassuring and gentle."
            elif sentiment == "frustrated":
                system_prompt += "\n\nThe user seems frustrated; briefly acknowledge this and focus on clear, concise help without being defensive."
            
            # For casual chat, we just use recent messages
            prompt = f"User: {user_message}"
            
            # Add conversation history if available
            if recent_messages:
                history_text = "\n".join([
                    f"{'User' if msg['role'] == 'user' else 'Assistant'}: {msg['content']}"
                    for msg in recent_messages[-5:]  # Last 5 for casual
                ])
                prompt = f"Recent conversation:\n{history_text}\n\nUser: {user_message}"
            
            max_tokens = 220
            
        else:  # medical mode
            system_prompt = MEDICAL_GROUNDED_SYSTEM
            
            # Adjust tone based on sentiment
            if sentiment == "anxious":
                system_prompt += "\n\nThe user appears anxious; respond in a calm, reassuring tone and avoid alarmist language."
            elif sentiment == "frustrated":
                system_prompt += "\n\nThe user appears frustrated; acknowledge their frustration briefly and give a very clear, concise answer."
            
            # Format context from documents and summary
            context = format_context_for_prompt(doc_snippets, long_term_summary)
            
            # Build medical prompt with context
            prompt_parts = []
            
            if recent_messages:
                history_text = "\n".join([
                    f"{'User' if msg['role'] == 'user' else 'Assistant'}: {msg['content']}"
                    for msg in recent_messages[-10:]  # Last 10 for medical
                ])
                prompt_parts.append(f"Recent conversation:\n{history_text}\n")
            
            prompt_parts.append(f"Context:\n{context}\n")
            prompt_parts.append(f"User's current question: {user_message}")
            
            prompt = "\n".join(prompt_parts)
            
            max_tokens = 600
        
        # Make LLM request with faster timeout for chat (30s instead of 90s)
        try:
            response = await self._make_request(
                prompt=prompt,
                system_prompt=system_prompt,
                timeout_override=30.0,  # Faster timeout for chat responses
                max_tokens=max_tokens
            )
            
            # Light post-processing: remove any preambles
            response = self._strip_preambles(response)
            
            logger.info(f"Chat response generated in {mode} mode ({len(response)} chars, sentiment: {sentiment})")
            return response
            
        except Exception as e:
            logger.error(f"Error in chat_with_patient: {e}")
            # Friendly fallback with context
            snippet = (user_message or "").strip()
            if len(snippet) > 40:
                snippet = snippet[:37] + "..."
                
            if mode == "casual":
                return f"I'm having a temporary issue responding to your message about '{snippet}'. Please try again in a moment."
            else:
                return (
                    f"I'm having trouble accessing your medical context for your question about '{snippet}' right now. "
                    "Please try again soon, and contact your healthcare provider if this is urgent."
                )
    
    def _strip_preambles(self, text: str) -> str:
        """Remove common LLM preambles like 'Sure! Here's...' or 'Based on...'"""
        try:
            lines = text.split('\n')
            
            # Preamble patterns to remove
            preambles = [
                "sure!", "sure,", "certainly!", "of course!",
                "here's", "here is", "based on", "according to the",
                "let me", "i'll", "i can", "i'd be happy to",
            ]
            
            # Check first line
            if lines and len(lines[0]) < 100:  # Only check short first lines
                first_line_lower = lines[0].lower().strip()
                if any(first_line_lower.startswith(p) for p in preambles):
                    # Remove first line
                    return '\n'.join(lines[1:]).strip()
            
            return text
        except Exception:
            return text
    
    async def build_long_term_summary(
        self,
        combined_text: str,
        max_chars: int = 8000,
    ) -> str:
        """
        Generate a 200-300 word long-term medical summary from user's documents and chat history.
        
        This summary is used to maintain context across conversations without
        bloating the context window.
        
        Args:
            combined_text: Combined text from documents and important messages
            max_chars: Maximum characters to process (to avoid timeout)
            
        Returns:
            200-300 word summary text
        """
        from .llm_prompts import SUMMARY_OF_USER_SYSTEM, SUMMARY_OF_USER_TEMPLATE
        
        # Truncate if too long to avoid timeout
        if len(combined_text) > max_chars:
            logger.warning(f"Combined text too long ({len(combined_text)} chars), truncating to {max_chars}")
            combined_text = combined_text[:max_chars] + "\n\n[... additional content truncated for processing ...]"
        
        try:
            # Format the prompt
            user_prompt = SUMMARY_OF_USER_TEMPLATE.format(combined_text=combined_text)
            
            # Make LLM request with lower temperature for consistency
            summary = await self._make_request(
                prompt=user_prompt,
                system_prompt=SUMMARY_OF_USER_SYSTEM
            )
            
            # Clean up the summary
            summary = summary.strip()
            
            # Ensure it's not too long (cap at ~400 words / 2500 chars)
            if len(summary) > 2500:
                logger.warning(f"Summary too long ({len(summary)} chars), truncating")
                summary = summary[:2500] + "..."
            
            logger.info(f"Generated long-term summary: {len(summary)} chars, ~{len(summary.split())} words")
            return summary
            
        except Exception as e:
            logger.error(f"Error building long-term summary: {e}")
            # Return a minimal fallback
            return "Medical history summary unavailable. Please upload documents or continue chatting to build your profile."

# Global instance for easy access
llm_service = MedicalLLMService()

# Convenience functions for direct use
async def summarize_document(document_text: str) -> Dict[str, Any]:
    """Convenience function to summarize a medical document"""
    async with MedicalLLMService() as service:
        return await service.summarize_medical_document(document_text)

async def answer_question(document_text: str, question: str) -> Dict[str, Any]:
    """Convenience function to answer a question about a medical document"""
    async with MedicalLLMService() as service:
        return await service.answer_medical_question(document_text, question)
