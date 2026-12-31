"""FAQ retrieval over each clinic's FAQ text, stored in Qdrant.

Chunks: one per section, one per fee-table row, one per doctor line, each with
a citation id like "hasya-dental#fees/root-canal-treatment".

Search is hybrid:
- dense: a multilingual embedding (fastembed paraphrase-multilingual-MiniLM-L12-v2,
  free and runs on the CPU), or a hashing embedder when that model can't be
  downloaded (EMBEDDINGS=hash forces it; tests use it);
- lexical: how many of the question's key words (after mapping common Hindi,
  Marathi and Hinglish words to English) a chunk contains.
An answer is given only when the best chunk covers more than half of the key
words; otherwise the FAQ agent says the information isn't in the clinic's text.

Qdrant runs in local mode (QDRANT_PATH, default ./qdrant_data) or against a
server (QDRANT_URL). Every point carries clinic_id and every search filters on it.
"""
import hashlib
import math
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COLLECTION = "clinic_faq"
DIM_HASH = 384

# Common words in Hindi, Marathi and Hinglish mapped to the English words the FAQ uses.
PHRASES = {
    "how much": "fee", "kitna": "fee", "kitne": "fee", "kiti": "fee", "किती": "fee", "कितना": "fee", "कितने": "fee",
    "खर्चा": "fee", "kharcha": "fee", "पैसे": "fee", "paise": "fee", "लागतात": "fee", "lagta": "fee", "lagte": "fee",
    "rate": "fee", "charges": "fee", "charge": "fee", "cost": "fee", "price": "fee", "fees": "fee", "शुल्क": "fee",
    "पेमेंट": "payment", "कार्ड": "card", "upi": "upi", "gpay": "upi", "phonepe": "upi",
    "पार्किंग": "parking", "park": "parking", "car": "parking", "bike": "parking",
    "रविवार": "sunday", "उघडे": "timings", "khula": "timings", "खुला": "timings",
    "open": "timings", "closed": "timings", "timing": "timings",
    "time table": "timings", "वेळ": "timings", "hours": "timings",
    "रूट कैनाल": "root canal", "रूट कॅनाल": "root canal", "rct": "root canal",
    "लेझर": "laser", "लेजर": "laser", "हेअर": "hair", "हेयर": "hair", "रिमूव्हल": "removal", "रिमूवल": "removal",
    "दात": "tooth", "दांत": "tooth", "daant": "tooth", "dant": "tooth", "teeth": "tooth",
    "safai": "cleaning", "सफाई": "cleaning", "saaf": "cleaning", "scaling": "cleaning",
    "pimples": "acne", "pimple": "acne", "daane": "acne", "दाने": "acne", "muhase": "acne", "मुरुम": "acne",
    "check-up": "consultation", "checkup": "consultation", "check up": "consultation", "जांच": "consultation",
    "consult": "consultation", "विमा": "insurance", "bima": "insurance",
    "पत्ता": "address", "location": "address", "where is": "address",
    # Hindi and Marathi fee and cleaning words (Devanagari is matched with the nukta removed).
    "फीस": "fee", "कितनी": "fee", "खर्च": "fee", "किंमत": "fee", "दाम": "fee", "चार्ज": "fee", "रेट": "fee",
    "साफ": "cleaning", "स्वच्छता": "cleaning",
    "nikalna": "extraction", "nikalne": "extraction", "nikalwana": "extraction", "nikalwane": "extraction",
    "nikalvana": "extraction", "nikalvane": "extraction", "kadhne": "extraction", "kadhaycha": "extraction",
    "निकालना": "extraction", "निकालने": "extraction", "निकलवाना": "extraction", "निकलवाने": "extraction",
    "काढणे": "extraction", "काढायचा": "extraction", "काढायचे": "extraction",
    # Romanized Hindi and Marathi fee words.
    "kitni": "fee", "kharch": "fee", "kimat": "fee", "kimmat": "fee", "daam": "fee",
    "rupaye": "fee", "rupees": "fee", "paisa": "fee",
    # Weekdays, written the way patients write them (full words only: "sun" is also the sun).
    "somvar": "monday", "somvari": "monday", "सोमवार": "monday",
    "mangalvar": "tuesday", "mangalvari": "tuesday", "मंगलवार": "tuesday", "मंगळवार": "tuesday",
    "budhvar": "wednesday", "budhvari": "wednesday", "बुधवार": "wednesday",
    "guruvar": "thursday", "guruvari": "thursday", "गुरुवार": "thursday", "veervar": "thursday",
    "shukravar": "friday", "shukravari": "friday", "शुक्रवार": "friday",
    "shanivar": "saturday", "shanivari": "saturday", "शनिवार": "saturday",
    "ravivar": "sunday", "ravivari": "sunday", "itwar": "sunday", "itvar": "sunday", "इतवार": "sunday",
    # Open, closed and timings.
    "chalu": "timings", "चालू": "timings", "उघडा": "timings", "उघडी": "timings", "khule": "timings",
    "khulta": "timings", "khulti": "timings", "खुलता": "timings", "खुलती": "timings", "band": "timings",
    "बंद": "timings", "kitne baje": "timings", "kiti vajta": "timings", "किती वाजता": "timings",
    "कितने बजे": "timings", "vel": "timings", "vela": "timings", "वेळा": "timings",
    "samay": "timings", "समय": "timings", "timing": "timings",
}
STOP = set("""a an the is are am was do does did you your we our i me my to for of on in at and or with can could
would will be have has there here what whats what's which who when how this that it its about please tell
want like any some somewhere available clinic clinics doctor doctors dr sir madam hi hello ok take accept near nearby close
ka ki ke hai hain kya aap mujhe mera meri ko se par bhi aur ya hota hoti
aahe ahe ka cha chi che madhe tumchya tumcha majha maza kay ahet aahet asate aste
क्या आप से है हैं का की के को मेरा मेरी होता होती लेते देते
आहे का चा ची चे मध्ये तुमच्या असते साठी किंवा क्लिनिक डॉक्टर
where why whom kahan kaha kidhar kaise kab kuthe kasa kashi kevha
कहाँ कहां कैसे कब क्यों कुठे कसे केव्हा कसा
करवाने करवाना करवानी करना करने कराना कराने लगता लगती लगेगा होगा होगी चाहिए बताइए बताओ बताएं जी
करायचे करायची करायचा करायला येतो येते लागतो लागते सांगा हवी हवा आहेत
karwana karwane karvana karna karne batao bataiye sanga sango get need
aste asto astat aahe asta hota hoti hote tak paryant तक पर्यंत dawakhana davakhana dawakhaana दवाखाना असतो असता असतात रहता रहती""".split())


NUKTA = "\u093c"
WORD = r"[a-z0-9]+|[\u0900-\u0963\u0966-\u097F]+"  # Latin words, or Devanagari without the danda (।)


def normalize(text: str) -> str:
    t = text.lower().replace(NUKTA, "")  # साफ़ and साफ, फ़ीस and फीस are the same word
    for k in sorted(PHRASES, key=len, reverse=True):
        if re.search(r"[a-z]", k):
            t = re.sub(rf"(?<![a-z]){re.escape(k)}(?![a-z])", f" {PHRASES[k]} ", t)
        else:
            t = t.replace(k.replace(NUKTA, ""), f" {PHRASES[k]} ")  # Devanagari: also matches with suffixes like साठी
    return t


def key_terms(text: str) -> list[str]:
    # The same word split as coverage() uses, so "x-ray" is looked up as "ray" on both sides.
    words = re.findall(WORD, normalize(text).replace("'", ""))
    out = []
    for w in words:
        if len(w) < 2 or w in STOP or w.isdigit():
            continue
        if w not in out:
            out.append(w)
    return out


def _stem(w: str) -> str:
    if len(w) > 3 and w.endswith("s"):
        w = w[:-1]
    return w[:5]


def coverage(terms: list[str], text: str) -> float:
    if not terms:
        return 0.0
    words = {_stem(x) for x in re.findall(WORD, normalize(text).replace("'", ""))}
    return sum(1 for t in terms if _stem(t) in words) / len(terms)


# ---------- chunks ----------

@dataclass
class Chunk:
    id: str
    clinic_id: str
    section: str
    text: str


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40]


def chunk_faq(clinic_id: str, markdown: str) -> list[Chunk]:
    body = markdown.split("---", 2)[-1] if markdown.startswith("---") else markdown
    out = []
    for m in re.finditer(r"^# (.+?)\n(.*?)(?=^# |\Z)", body, re.M | re.S):
        title, content = m[1].strip(), m[2].strip()
        out.append(Chunk(f"{clinic_id}#{_slug(title)}", clinic_id, title, f"{title}\n{content}"))
        for line in content.splitlines():
            line = line.strip()
            if line.startswith("|") and not set(line) <= set("|- ") and "Service" not in line:
                cells = [c.strip() for c in line.strip("|").split("|")]
                if len(cells) >= 3:
                    out.append(Chunk(f"{clinic_id}#{_slug(title)}/{_slug(cells[0])}", clinic_id, title,
                                     f"Fee for {cells[0]}: {cells[2]} INR ({cells[1]})."))
            elif line.startswith("- ") and title.lower().startswith("doctor"):
                name = line[2:].split(",")[0]
                out.append(Chunk(f"{clinic_id}#{_slug(title)}/{_slug(name)}", clinic_id, title, line[2:]))
    return out


# ---------- embeddings ----------

class HashEmbedder:
    """Deterministic bag of words and character trigrams. Works offline; weaker than a real model."""
    name = "hash-384"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * DIM_HASH
            norm = normalize(t)
            feats = re.findall(r"[a-z0-9]+|[\u0900-\u097F]+", norm)
            feats += [norm[i:i + 3] for i in range(max(0, len(norm) - 2))]
            for f in feats:
                h = int(hashlib.md5(f.encode()).hexdigest(), 16)
                v[h % DIM_HASH] += 1.0 if (h >> 8) & 1 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class FastEmbedder:
    def __init__(self, model: str):
        from fastembed import TextEmbedding
        self.model = TextEmbedding(model)
        self.name = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self.model.embed(texts)]


_embedder = None
_lock = threading.RLock()


def embedder():
    global _embedder
    with _lock:
        if _embedder is None:
            mode = os.environ.get("EMBEDDINGS", "auto")
            model = os.environ.get("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
            if mode in ("auto", "fastembed"):
                try:
                    _embedder = FastEmbedder(model)
                except Exception as e:  # offline, blocked download, or fastembed missing
                    if mode == "fastembed":
                        raise
                    print(f"[rag] fastembed unavailable ({type(e).__name__}); using the hash embedder")
            if _embedder is None:
                _embedder = HashEmbedder()
        return _embedder


# ---------- store ----------

class FaqIndex:
    def __init__(self, location: str | None = None):
        from qdrant_client import QdrantClient
        url = os.environ.get("QDRANT_URL")
        if url:
            self.client = QdrantClient(url=url, api_key=os.environ.get("QDRANT_API_KEY"), timeout=60)
        elif (location or os.environ.get("QDRANT_PATH", "./qdrant_data")) == ":memory:":
            self.client = QdrantClient(location=":memory:")
        else:
            self.client = QdrantClient(path=location or os.environ.get("QDRANT_PATH", "./qdrant_data"))
        self.emb = embedder()
        self.chunks: dict[str, list[Chunk]] = {}

    def _ensure_collection(self, dim: int) -> None:
        from qdrant_client import models as qm
        if not self.client.collection_exists(COLLECTION):
            self.client.create_collection(COLLECTION, vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE))
            if os.environ.get("QDRANT_URL"):  # local mode has no payload indexes
                self.client.create_payload_index(COLLECTION, "clinic_id", qm.PayloadSchemaType.KEYWORD)

    def index_clinic(self, clinic_id: str, markdown: str | None = None) -> int:
        """(Re)index one clinic. Safe to run again: old points of that clinic are replaced."""
        from qdrant_client import models as qm
        if markdown is None:
            p = ROOT / "data/faq" / f"{clinic_id}.md"
            markdown = p.read_text(encoding="utf-8") if p.exists() else ""
        chunks = chunk_faq(clinic_id, markdown)
        vecs = self.emb.embed([c.text for c in chunks]) if chunks else []
        self._ensure_collection(len(vecs[0]) if vecs else DIM_HASH)
        self.client.delete(COLLECTION, points_selector=qm.FilterSelector(filter=qm.Filter(
            must=[qm.FieldCondition(key="clinic_id", match=qm.MatchValue(value=clinic_id))])))
        if chunks:
            self.client.upsert(COLLECTION, points=[
                qm.PointStruct(id=int(hashlib.md5(c.id.encode()).hexdigest()[:15], 16), vector=v,
                               payload={"clinic_id": c.clinic_id, "chunk_id": c.id, "section": c.section,
                                        "text": c.text, "embedder": self.emb.name})
                for c, v in zip(chunks, vecs)])
        self.chunks[clinic_id] = chunks
        return len(chunks)

    def _clinic_chunks(self, clinic_id: str) -> list[Chunk]:
        if clinic_id not in self.chunks:
            from qdrant_client import models as qm
            flt = qm.Filter(must=[qm.FieldCondition(key="clinic_id", match=qm.MatchValue(value=clinic_id))])
            pts = []
            if self.client.collection_exists(COLLECTION):
                pts, _ = self.client.scroll(COLLECTION, scroll_filter=flt, limit=500, with_payload=True)
            if not pts:
                self.index_clinic(clinic_id)
            else:
                self.chunks[clinic_id] = [Chunk(p.payload["chunk_id"], clinic_id, p.payload["section"], p.payload["text"])
                                          for p in pts]
        return self.chunks[clinic_id]

    def search(self, clinic_id: str, question: str, k: int = 4) -> list[dict]:
        from qdrant_client import models as qm
        chunks = {c.id: c for c in self._clinic_chunks(clinic_id)}
        terms = key_terms(question)
        flt = qm.Filter(must=[qm.FieldCondition(key="clinic_id", match=qm.MatchValue(value=clinic_id))])
        dense = {}
        if chunks:
            res = self.client.query_points(COLLECTION, query=self.emb.embed([question])[0], query_filter=flt,
                                           limit=12, with_payload=True).points
            dense = {p.payload["chunk_id"]: float(p.score) for p in res}
        scored = []
        for cid, c in chunks.items():
            cov = coverage(terms, c.text)
            # Row and doctor chunks are more precise than whole sections, so they win ties.
            specific = 0.1 if "/" in cid else 0.0
            scored.append({"chunk_id": cid, "section": c.section, "text": c.text, "coverage": round(cov, 3),
                           "dense": round(dense.get(cid, 0.0), 3),
                           "score": round(0.7 * cov + 0.3 * max(dense.get(cid, 0.0), 0) + specific, 3)})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return [dict(s, terms=terms) for s in scored[:k]]


ANSWER_MIN_COVERAGE = 0.5  # the best chunk must cover MORE than half of the key words

_index: FaqIndex | None = None


def faq_index() -> FaqIndex:
    global _index
    with _lock:
        if _index is None:
            _index = FaqIndex()
    return _index


def set_faq_index(index: FaqIndex | None) -> None:
    global _index
    _index = index


ASK_MODEL_MIN_COVERAGE = 0.25  # with a real model, a partial match goes to the model, which may say NOT_IN_DOCS


def answerable(hits: list[dict]) -> bool:
    return bool(hits) and hits[0]["coverage"] > ANSWER_MIN_COVERAGE


def gate(hits: list[dict], real_model: bool) -> str:
    """'answer' (clear match), 'ask_model' (partial match, a real model reads the passages and
    may still refuse) or 'refuse'. The scripted stand-in can't judge a partial match, so it refuses."""
    if answerable(hits):
        return "answer"
    if real_model and hits and hits[0]["coverage"] >= ASK_MODEL_MIN_COVERAGE:
        return "ask_model"
    return "refuse"
