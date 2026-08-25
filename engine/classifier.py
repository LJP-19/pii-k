"""
engine/classifier.py
====================
Document type classifier — Option B.

Classifies a document into one of several types based on keyword
frequency scoring. The classification result is used by detect_pii to:
  1. Activate domain-specific field contexts
  2. Boost sensitivity for domain-specific PII patterns
  3. Enable cross-reference resolution (Option C)

Classification is fast (pure regex keyword counting, no ML).
"""

import re
from dataclasses import dataclass, field
from typing import Optional


# ─────────────────────────────────────────────
#  DOCUMENT TYPE DEFINITIONS
# ─────────────────────────────────────────────

@dataclass
class DocType:
    name: str
    keywords: list[str]         # high-weight keywords (2 pts each)
    weak_keywords: list[str]    # low-weight keywords (1 pt each)
    threshold: int              # minimum score to classify as this type


_DOC_TYPES = [
    DocType(
        "tax_form",
        keywords=[
            "w-2", "w2", "1040", "1099", "8821", "2848", "schedule",
            "employer identification number", "employee's social security",
            "withholding", "wages", "taxable", "irs", "internal revenue",
            "form 941", "form 1120", "form 1065", "tax year", "federal income tax",
            "state income tax", "efile", "refund", "adjusted gross income",
        ],
        weak_keywords=[
            "tax", "employer", "employee", "ein", "ssn", "omb", "fiscal",
            "deduction", "exemption", "return", "filing",
        ],
        threshold=4,
    ),
    DocType(
        "medical",
        keywords=[
            "patient", "diagnosis", "physician", "prescription", "medication",
            "icd-10", "cpt", "npi", "medical record", "mrn", "treatment",
            "hospital", "clinic", "laboratory", "lab result", "radiology",
            "allergy", "immunization", "insurance claim", "eob", "hipaa",
            "date of service", "provider", "referring physician",
        ],
        weak_keywords=[
            "doctor", "nurse", "health", "medical", "drug", "symptom",
            "blood", "chart", "admission", "discharge", "diagnosis",
        ],
        threshold=4,
    ),
    DocType(
        "legal",
        keywords=[
            "plaintiff", "defendant", "attorney", "counsel", "court",
            "whereas", "hereinafter", "agreement", "contract", "liability",
            "indemnify", "arbitration", "jurisdiction", "governing law",
            "executed this", "in witness whereof", "notary", "affidavit",
            "deposition", "exhibit", "counsel of record", "bar number",
        ],
        weak_keywords=[
            "party", "parties", "terms", "conditions", "clause", "shall",
            "agreement", "legal", "law", "rights", "obligations", "breach",
        ],
        threshold=4,
    ),
    DocType(
        "hr",
        keywords=[
            "employee", "employer", "salary", "compensation", "benefits",
            "performance review", "direct deposit", "payroll", "pto",
            "fmla", "cobra", "401k", "w-4", "i-9", "onboarding",
            "termination", "resignation", "job title", "department",
            "human resources", "personnel file",
        ],
        weak_keywords=[
            "hire", "employment", "position", "manager", "supervisor",
            "vacation", "leave", "bonus", "raise", "promotion",
        ],
        threshold=4,
    ),
    DocType(
        "financial",
        keywords=[
            "account number", "routing number", "bank statement", "iban",
            "swift", "wire transfer", "credit card", "debit card",
            "balance", "transaction", "deposit", "withdrawal", "ach",
            "brokerage", "investment", "portfolio", "dividend", "interest",
            "loan", "mortgage", "principal", "amortization",
        ],
        weak_keywords=[
            "bank", "account", "balance", "payment", "invoice", "amount",
            "currency", "fund", "asset", "liability", "debit", "credit",
        ],
        threshold=4,
    ),
    DocType(
        "insurance",
        keywords=[
            "policy number", "policyholder", "beneficiary", "premium",
            "deductible", "copay", "coinsurance", "claim number",
            "insured", "underwriter", "coverage", "exclusion",
            "effective date", "expiration date", "insurance company",
        ],
        weak_keywords=[
            "insurance", "policy", "claim", "coverage", "risk", "loss",
            "adjuster", "benefit", "plan",
        ],
        threshold=4,
    ),
    DocType(
        "correspondence",
        keywords=[
            "dear", "sincerely", "regards", "to whom it may concern",
            "please find attached", "as per", "following up",
            "please let me know", "best regards", "kind regards",
        ],
        weak_keywords=[
            "hi", "hello", "thanks", "thank you", "please", "attached",
            "forwarded", "reply", "message",
        ],
        threshold=3,
    ),
    DocType(
        "international",
        keywords=[
            "dni", "nie", "nif", "rfc", "cpf", "cnpj", "sin", "tfn",
            "national insurance", "passport number", "visa number",
            "iban", "bic", "swift", "vat number", "vat id",
            "tax identification", "fiscal code", "codice fiscale",
        ],
        weak_keywords=[
            "international", "foreign", "overseas", "country", "citizen",
            "residence permit", "work permit",
        ],
        threshold=3,
    ),
]


@dataclass
class Classification:
    doc_type: str               # e.g. "tax_form", "medical", "unknown"
    scores: dict[str, int]      # all type scores for debugging
    confidence: float           # 0.0-1.0
    features: list[str]        # matched keywords (for debugging)


def classify_document(text: str) -> Classification:
    """
    Score a document against all known types and return the best match.

    Uses keyword frequency scoring — no ML, runs in microseconds.
    Returns "unknown" if no type reaches its threshold.
    """
    text_lower = text.lower()
    scores: dict[str, int] = {}
    all_features: dict[str, list[str]] = {}

    for dt in _DOC_TYPES:
        score = 0
        features = []
        for kw in dt.keywords:
            if kw in text_lower:
                score += 2
                features.append(kw)
        for kw in dt.weak_keywords:
            if kw in text_lower:
                score += 1
                features.append(kw)
        scores[dt.name] = score
        all_features[dt.name] = features

    # Find the winner
    best_type = max(scores, key=lambda k: scores[k])
    best_score = scores[best_type]

    # Find the threshold for the winner
    threshold = next(dt.threshold for dt in _DOC_TYPES if dt.name == best_type)

    if best_score < threshold:
        return Classification(
            doc_type="unknown",
            scores=scores,
            confidence=0.0,
            features=[],
        )

    # Confidence: ratio of our score to max possible score
    max_score = next(
        len(dt.keywords) * 2 + len(dt.weak_keywords)
        for dt in _DOC_TYPES if dt.name == best_type
    )
    confidence = min(1.0, best_score / max(1, max_score * 0.4))

    return Classification(
        doc_type=best_type,
        scores=scores,
        confidence=round(confidence, 2),
        features=all_features[best_type][:10],
    )


# ─────────────────────────────────────────────
#  DOMAIN-SPECIFIC FIELD CONTEXTS
# ─────────────────────────────────────────────
# Additional field contexts activated only when a specific document type
# is detected. These are more aggressive (lower specificity) patterns that
# would cause false positives on general documents.

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    pass

DOMAIN_FIELD_CONTEXTS: dict[str, list[tuple]] = {
    "medical": [
        # Sensitive health info that appears in medical docs but not others
        (re.compile(r"allergic\s+to|allergies?", re.I),          "ACCOUNT", 1),
        (re.compile(r"diagnosis|dx\s*:", re.I),                   "ACCOUNT", 1),
        (re.compile(r"medications?\s*(?:list)?:", re.I),          "ACCOUNT", 2),
        (re.compile(r"referring\s+physician", re.I),              "PERSON",  1),
        (re.compile(r"attending\s+physician", re.I),              "PERSON",  1),
        (re.compile(r"primary\s+care\s+(?:physician|provider)", re.I), "PERSON", 1),
        (re.compile(r"subscriber\s+(?:name|id)", re.I),           "PERSON",  1),
        (re.compile(r"guarantor", re.I),                          "PERSON",  1),
        (re.compile(r"next\s+of\s+kin", re.I),                   "PERSON",  1),
        (re.compile(r"emergency\s+contact\s+(?:name)?", re.I),   "PERSON",  1),
    ],
    "legal": [
        (re.compile(r"plaintiff'?s?\s+name", re.I),               "PERSON",  1),
        (re.compile(r"defendant'?s?\s+name", re.I),               "PERSON",  1),
        (re.compile(r"attorney\s+(?:of\s+record|for)", re.I),     "PERSON",  1),
        (re.compile(r"notary\s+public", re.I),                    "PERSON",  1),
        (re.compile(r"witness(?:es)?\s*:", re.I),                 "PERSON",  2),
        (re.compile(r"signatory|signator(?:ies)?", re.I),         "PERSON",  1),
        (re.compile(r"case\s+(?:number|no\.?|#)", re.I),          "ACCOUNT", 1),
        (re.compile(r"docket\s+(?:number|no\.?|#)", re.I),        "ACCOUNT", 1),
        (re.compile(r"contract\s+(?:number|id|#)", re.I),         "ACCOUNT", 1),
    ],
    "hr": [
        (re.compile(r"employee\s+(?:name|full\s+name)", re.I),    "PERSON",  1),
        (re.compile(r"supervisor'?s?\s+name", re.I),              "PERSON",  1),
        (re.compile(r"emergency\s+contact\s+(?:name)?", re.I),   "PERSON",  2),
        (re.compile(r"next\s+of\s+kin", re.I),                   "PERSON",  1),
        (re.compile(r"beneficiary\s+(?:name)?", re.I),            "PERSON",  1),
        (re.compile(r"national\s+(?:id|identification)", re.I),   "ACCOUNT", 1),
        (re.compile(r"badge\s+(?:number|id|#)", re.I),            "ACCOUNT", 1),
        (re.compile(r"payroll\s+(?:id|number)", re.I),            "ACCOUNT", 1),
    ],
    "financial": [
        (re.compile(r"account\s+holder", re.I),                   "PERSON",  1),
        (re.compile(r"primary\s+account\s+holder", re.I),         "PERSON",  1),
        (re.compile(r"joint\s+account\s+holder", re.I),           "PERSON",  1),
        (re.compile(r"authorized\s+(?:signer|user)", re.I),       "PERSON",  1),
        (re.compile(r"tax\s+id\s+(?:number|#)", re.I),            "SSN",     1),
        (re.compile(r"card\s+(?:number|#)", re.I),                "ACCOUNT", 1),
        (re.compile(r"routing\s+(?:number|#)", re.I),             "ACCOUNT", 1),
        (re.compile(r"swift\s+(?:code|bic)", re.I),               "ACCOUNT", 1),
    ],
    "insurance": [
        (re.compile(r"policyholder\s+(?:name)?", re.I),           "PERSON",  1),
        (re.compile(r"insured\s+(?:name)?", re.I),                "PERSON",  1),
        (re.compile(r"beneficiary\s+(?:name)?", re.I),            "PERSON",  1),
        (re.compile(r"claimant", re.I),                           "PERSON",  1),
        (re.compile(r"policy\s+(?:number|no\.?|#)", re.I),        "ACCOUNT", 1),
        (re.compile(r"claim\s+(?:number|no\.?|#)", re.I),         "ACCOUNT", 1),
        (re.compile(r"member\s+(?:id|number|#)", re.I),           "ACCOUNT", 1),
        (re.compile(r"group\s+(?:number|no\.?|#)", re.I),         "ACCOUNT", 1),
    ],
    "international": [
        # UK
        (re.compile(r"national\s+insurance\s+(?:number|no\.?|#)", re.I), "ACCOUNT", 1),
        (re.compile(r"NI\s+(?:number|no\.?|#)", re.I),            "ACCOUNT", 1),
        # Canada
        (re.compile(r"social\s+insurance\s+(?:number|#)", re.I),  "SSN",     1),
        (re.compile(r"SIN\s*[:\s#]", re.I),                       "SSN",     1),
        # Australia
        (re.compile(r"tax\s+file\s+(?:number|no\.?|#)", re.I),    "SSN",     1),
        (re.compile(r"TFN\s*[:\s#]", re.I),                       "SSN",     1),
        # Europe
        (re.compile(r"DNI\s*[:\s#]|NIE\s*[:\s#]|NIF\s*[:\s#]", re.I), "ACCOUNT", 1),
        (re.compile(r"codice\s+fiscale", re.I),                   "ACCOUNT", 1),
        (re.compile(r"numéro\s+de\s+sécurité", re.I),             "SSN",     1),
        # Latin America
        (re.compile(r"RFC\s*[:\s#]|CURP\s*[:\s#]", re.I),        "ACCOUNT", 1),
        (re.compile(r"CPF\s*[:\s#]|CNPJ\s*[:\s#]", re.I),        "ACCOUNT", 1),
        # Generic
        (re.compile(r"passport\s+(?:number|no\.?|#)", re.I),      "ACCOUNT", 1),
        (re.compile(r"visa\s+(?:number|no\.?|#)", re.I),          "ACCOUNT", 1),
    ],
}


# ─────────────────────────────────────────────
#  OPTION C — CROSS-REFERENCE RESOLUTION
# ─────────────────────────────────────────────

_ROLE_REFS = {
    # Tax / legal
    "tax_form":    r'\b(?:the\s+taxpayer|the\s+employee|the\s+employer|'
                   r'the\s+filer|the\s+declarant)\b',
    "legal":       r'\b(?:the\s+plaintiff|the\s+defendant|the\s+claimant|'
                   r'the\s+petitioner|the\s+respondent|the\s+appellant|'
                   r'the\s+party|hereinafter\s+referred)\b',
    "medical":     r'\b(?:the\s+patient|the\s+subscriber|the\s+insured|'
                   r'the\s+member|the\s+beneficiary)\b',
    "hr":          r'\b(?:the\s+employee|the\s+worker|the\s+associate|'
                   r'the\s+staff\s+member|the\s+contractor)\b',
    "financial":   r'\b(?:the\s+account\s+holder|the\s+client|'
                   r'the\s+customer|the\s+borrower|the\s+depositor)\b',
    "insurance":   r'\b(?:the\s+policyholder|the\s+insured|the\s+claimant|'
                   r'the\s+subscriber|the\s+beneficiary)\b',
}


def get_role_ref_pattern(doc_type: str) -> Optional[re.Pattern]:
    """Return a compiled regex for role-reference pronouns in this doc type."""
    pat_str = _ROLE_REFS.get(doc_type)
    if pat_str:
        return re.compile(pat_str, re.IGNORECASE)
    return None
