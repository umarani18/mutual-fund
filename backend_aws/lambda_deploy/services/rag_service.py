import os
import json
import logging
import requests
import time
import re
from typing import List, Dict, Any
from pinecone import Pinecone, ServerlessSpec
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

class RAGService:
    def __init__(self):
        self.api_key = os.getenv("PINECONE_API_KEY")
        self.index_name = os.getenv("PINECONE_INDEX_NAME", "finchat-knowledge")
        self.hf_token = os.getenv("HF_TOKEN")
        self.model_id = "BAAI/bge-large-en-v1.5"
        self.api_url = f"https://router.huggingface.co/pipeline/feature-extraction/{self.model_id}"
        
        self.pc = None
        self.index = None
        self.local_documents: List[Dict[str, Any]] = []
        
        # Initialize Pinecone
        if self.api_key and self.api_key != "your_pinecone_api_key":
            try:
                self.pc = Pinecone(api_key=self.api_key)
                
                # Check for existing index
                if self.index_name not in [idx.name for idx in self.pc.list_indexes()]:
                    logger.info(f"Creating Pinecone index: {self.index_name}")
                    self.pc.create_index(
                        name=self.index_name,
                        dimension=1024, # bge-large is 1024
                        metric='cosine',
                        spec=ServerlessSpec(cloud='aws', region='us-east-1')
                    )
                
                self.index = self.pc.Index(self.index_name)
                logger.info(f"✅ Pinecone connected using API (No local model needed)")
            except Exception as e:
                logger.error(f"Pinecone initialization error: {e}")
        else:
            logger.warning("Pinecone API Key missing or default.")

        self._load_local_knowledge_base()

    def _load_local_knowledge_base(self):
        """Load checked-in knowledge files for offline/local retrieval fallback."""
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "rag"))
        json_path = os.path.join(base_dir, "knowledge_base.json")
        md_path = os.path.join(base_dir, "faqs_knowledge.md")
        documents: List[Dict[str, Any]] = []

        if os.path.exists(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for item in data.get("general_knowledge", []):
                    topic = item.get("topic", "").strip()
                    content = item.get("content", "").strip()
                    questions = item.get("questions", [])
                    text = f"Topic: {topic}\nContent: {content}"
                    documents.append(
                        {
                            "source": "json",
                            "topic": topic,
                            "questions": questions,
                            "text": text,
                            "content": content,
                        }
                    )
            except Exception as e:
                logger.error(f"Error loading local JSON knowledge: {e}")

        if os.path.exists(md_path):
            try:
                with open(md_path, "r", encoding="utf-8") as f:
                    content = f.read()
                chunks = [c.strip() for c in content.split("---") if c.strip()]
                for chunk in chunks:
                    heading_match = re.search(r"^###\s+(.+)$", chunk, flags=re.MULTILINE)
                    topic = heading_match.group(1).strip() if heading_match else ""
                    documents.append(
                        {
                            "source": "md",
                            "topic": topic,
                            "questions": [],
                            "text": chunk,
                            "content": chunk,
                        }
                    )
            except Exception as e:
                logger.error(f"Error loading local markdown knowledge: {e}")

        self.local_documents = documents

    def _query_local_knowledge(self, query: str, top_k: int = 3) -> str:
        """Simple token-overlap retrieval over local knowledge files."""
        if not query or not self.local_documents:
            return ""

        query_low = query.lower()
        query_tokens = {
            token for token in re.findall(r"[a-z0-9]+", query_low)
            if len(token) > 2
        }

        scored_docs = []
        for doc in self.local_documents:
            haystacks = [doc.get("topic", ""), doc.get("text", "")]
            haystacks.extend(doc.get("questions", []))
            combined = " ".join(haystacks).lower()
            doc_tokens = {
                token for token in re.findall(r"[a-z0-9]+", combined)
                if len(token) > 2
            }
            overlap = len(query_tokens & doc_tokens)
            phrase_bonus = 0
            if doc.get("topic") and doc["topic"].lower() in query_low:
                phrase_bonus += 5
            if any(question.lower() in query_low or query_low in question.lower() for question in doc.get("questions", [])):
                phrase_bonus += 8
            if query_low in combined:
                phrase_bonus += 4
            score = overlap + phrase_bonus
            if score > 0:
                scored_docs.append((score, doc.get("text", "").strip()))

        scored_docs.sort(key=lambda item: item[0], reverse=True)
        selected = []
        seen = set()
        for _, text in scored_docs:
            if text and text not in seen:
                selected.append(text)
                seen.add(text)
            if len(selected) >= top_k:
                break
        return "\n\n".join(selected)

    def _get_embedding(self, text: str) -> List[float]:
        """Fetch embedding from Hugging Face Inference API"""
        if not self.hf_token:
            logger.error("HF_TOKEN missing in environment variables")
            return []

        headers = {"Authorization": f"Bearer {self.hf_token}"}
        payload = {"inputs": text, "options": {"wait_for_model": True}}
        
        try:
            response = requests.post(self.api_url, headers=headers, json=payload)
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"HF API Error: {response.status_code} - {response.text}")
                return []
        except Exception as e:
            logger.error(f"Error calling HF API: {e}")
            return []

    def query_knowledge(self, query: str, top_k: int = 3) -> str:
        """Query Pinecone for relevant context"""
        if not self.index:
            return self._query_local_knowledge(query, top_k=top_k)

        try:
            # Generate embedding via API
            query_vector = self._get_embedding(query)
            if not query_vector:
                return self._query_local_knowledge(query, top_k=top_k)
            
            # Search Pinecone
            results = self.index.query(
                vector=query_vector,
                top_k=top_k,
                include_metadata=True
            )
            
            # Combine results into context
            contexts = [match['metadata']['text'] for match in results['matches'] if 'text' in match['metadata']]
            if contexts:
                return "\n\n".join(contexts)
            return self._query_local_knowledge(query, top_k=top_k)
        except Exception as e:
            logger.error(f"Error querying Pinecone: {e}")
            return self._query_local_knowledge(query, top_k=top_k)

    def index_knowledge_base(self, json_path: str = None, md_path: str = None):
        """Helper to index the files created previously"""
        if not self.index:
            logger.error("Cannot index: Pinecone not initialized")
            return

        documents = []
        
        # Parse JSON if provided
        if json_path and os.path.exists(json_path):
            try:
                with open(json_path, 'r') as f:
                    data = json.load(f)
                    for item in data.get('general_knowledge', []):
                        text = f"Topic: {item['topic']}\nContent: {item['content']}"
                        documents.append(text)
            except Exception as e:
                logger.error(f"Error loading JSON knowledge: {e}")

        # Basic chunking for MD if provided
        if md_path and os.path.exists(md_path):
            try:
                with open(md_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                    chunks = [c.strip() for c in content.split('---') if c.strip()]
                    documents.extend(chunks)
            except Exception as e:
                logger.error(f"Error loading MD knowledge: {e}")

        if not documents:
            logger.warning("No documents found to index")
            return

        # Prepare vectors
        vectors = []
        for i, doc in enumerate(documents):
            emb = self._get_embedding(doc)
            if emb:
                vectors.append({
                    "id": f"vec_{i}",
                    "values": emb,
                    "metadata": {"text": doc}
                })
                # Simple rate limit protection for free API
                if i % 5 == 0: time.sleep(0.5)
            
        # Upsert to Pinecone
        try:
            for j in range(0, len(vectors), 100):
                self.index.upsert(vectors[j:j+100])
            logger.info(f"Successfully indexed {len(vectors)} documents to Pinecone")
        except Exception as e:
            logger.error(f"Error upserting to Pinecone: {e}")

# Singleton instance
rag_service = RAGService()
