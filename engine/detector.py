"""
engine/detector.py
==================
Universal PII detection pipeline — works on any document type.

Architecture (four passes):

PASS 1 — FIELD-CONTEXT
  Label-driven detection for structured forms (IRS, medical, HR, legal,
  financial). Identifies known field labels and claims their values with
  the correct PII type before any NER or regex runs. Covers W-2, 1040,
  1099, 8821, 2848, medical records, employment files, contracts, bank
  statements, and general labelled forms.

PASS 2 — REGEX (format-based, universal)
  Unambiguous PII patterns: SSN, EIN, ITIN, phone (US + international),
  email, DOB, credit card, IBAN, NPI, passport, driver's license, IP
  address, medical record numbers, routing numbers, account numbers.

PASS 2b — ADDRESS
  Runs before NER so city names inside addresses are pre-claimed.

PASS 3 — PRESIDIO + MULTILINGUAL NER
  Detects person names and organisation names using Microsoft Presidio
  (backed by en_core_web_lg) plus xx_ent_wiki_sm for non-Latin scripts.

Nothing in this module touches the filesystem, UI, or Qt objects.
"""

import re
import string
from dataclasses import dataclass
from typing import Optional

import usaddress

from engine.models import get_nlp
from engine.registry import EntityRegistry
from engine.classifier import (
    classify_document, Classification,
    DOMAIN_FIELD_CONTEXTS, get_role_ref_pattern,
)
from engine.names import is_name, is_surname, is_firstname


# ─────────────────────────────────────────────
#  DATA MODEL
# ─────────────────────────────────────────────

@dataclass
class PIIHit:
    """One detected PII item within a page's text."""
    start     : int
    end       : int
    pii_type  : str
    original  : str
    pseudonym : str  = ""
    skipped   : bool = False
    file      : str  = ""
    page      : int  = 0
    confidence: str  = "high"


# ─────────────────────────────────────────────
#  REGEX PATTERNS
# ─────────────────────────────────────────────

PATTERNS = {
    # ── US Government IDs ─────────────────────────────────────────────────
    "SSN":  re.compile(r'\b(\d{3}[-–]\d{2}[-–]\d{4})\b'),
    "ITIN": re.compile(r'\b(9\d{2}[-–][7-9]\d[-–]\d{4})\b'),
    "EIN":  re.compile(r'\b(\d{2}-\d{6,8})\b'),
    "NPI":  re.compile(
        r'\b(?:NPI[:\s#]*(\d{10})|(?<!\d)(1\d{9})(?!\d))',
        re.IGNORECASE,
    ),
    "CAF":  re.compile(r'\b(\d{5,}[\d ]*[A-Z]{1,2})\b'),
    "PTIN": re.compile(r'\b(P0\d{6,8})\b'),
    "STATE_EIN": re.compile(r'\b(\d{2,3}-\d{3,7}(?:-\d{2,4})?)\b'),
    "MRN":  re.compile(
        r'\b(?:MRN|Medical\s+Record\s+(?:Number|No\.?|#))[:\s#]*(\d{5,12})\b',
        re.IGNORECASE,
    ),

    # ── Financial ─────────────────────────────────────────────────────────
    "CREDIT_CARD": re.compile(
        r'\b((?:4\d{12}(?:\d{3})?'        # Visa
        r'|5[1-5]\d{14}'                   # Mastercard
        r'|3[47]\d{13}'                    # Amex
        r'|6(?:011|5\d{2})\d{12}'         # Discover
        r'|3(?:0[0-5]|[68]\d)\d{11}'      # Diners
        r'))\b'
    ),
    "IBAN": re.compile(
        r'\b([A-Z]{2}\d{2}(?:\s?\d{4}){3,5}(?:\s?\d{1,4})?)\b'
    ),
    "ROUTING": re.compile(
        r'\b(?:routing|aba|transit)[:\s#]*(\d{9})\b',
        re.IGNORECASE,
    ),
    "ACCOUNT": re.compile(
        r'\b(?:account|acct|acct\.|a/c)[^\d]{0,10}(\d{5,17})\b',
        re.IGNORECASE,
    ),

    # ── Contact ───────────────────────────────────────────────────────────
    "PHONE": re.compile(
        r'(?:'
        # International with country code
        r'\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?[\s.\-]?\d{3,4}[\s.\-]?\d{3,4}'
        r'|'
        # US formats
        r'\+?1?[\s.\-]?\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}'
        r'|'
        # 10-digit with separators
        r'\d{3}[\s.\-–]\d{3}[\s.\-–]\d{4}'
        r')'
    ),
    "EMAIL": re.compile(
        r'\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}\b'
    ),
    "IP_ADDRESS": re.compile(
        r'\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b'
    ),

    # ── Identity Documents ────────────────────────────────────────────────
    "PASSPORT": re.compile(
        r'\b(?:passport|pass\.?\s*no\.?)[:\s#]*([A-Z]{1,2}\d{6,9})\b',
        re.IGNORECASE,
    ),
    "DRIVER_LICENSE": re.compile(
        r"\b(?:driver'?s?\s+licen[sc]e|DL|D\.?L\.?)[:\s#]*([A-Z]\d{7,8}|\d{7,9})\b",
        re.IGNORECASE,
    ),
    "VIN": re.compile(r'\b([A-HJ-NPR-Z0-9]{17})\b'),

    # ── Dates ─────────────────────────────────────────────────────────────
    "DOB": re.compile(
        r'\b((?:0?[1-9]|1[0-2])[/\-](?:0?[1-9]|[12]\d|3[01])[/\-]'
        r'(?:19[2-9]\d|20[012]\d))\b'
    ),
    # Date ranges — both dates in a range are PII (e.g. tax year 01/01/2024–12/31/2024)
    "DATE_RANGE": re.compile(
        r'\b((?:0?[1-9]|1[0-2])[/\-](?:0?[1-9]|[12]\d|3[01])[/\-]'
        r'(?:19[2-9]\d|20[012]\d))'
        r'\s*(?:through|to|–|-|—)\s*'
        r'((?:0?[1-9]|1[0-2])[/\-](?:0?[1-9]|[12]\d|3[01])[/\-]'
        r'(?:19[2-9]\d|20[012]\d))\b'
    ),

    # ── International National IDs (Option D) ────────────────────────────
    # UK National Insurance: AB 12 34 56 C
    "UK_NI": re.compile(
        r'\b([A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D])\b',
        re.IGNORECASE,
    ),
    # Canadian Social Insurance Number: DDD-DDD-DDD
    "CA_SIN": re.compile(r'\b(\d{3}[-\s]\d{3}[-\s]\d{3})\b'),
    # Australian Tax File Number: DDD DDD DDD or DDDDDDDDD
    "AU_TFN": re.compile(r'\b(\d{3}\s\d{3}\s\d{3}|\d{9})\b'),
    # Brazilian CPF: DDD.DDD.DDD-DD
    "BR_CPF": re.compile(r'\b(\d{3}\.\d{3}\.\d{3}-\d{2})\b'),
    # Brazilian CNPJ: DD.DDD.DDD/DDDD-DD
    "BR_CNPJ": re.compile(r'\b(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})\b'),
    # French INSEE (social security): 1 or 2 + 12 digits
    "FR_INSEE": re.compile(r'\b([12]\s?\d{2}\s?\d{2}\s?\d{2}\s?\d{3}\s?\d{3}\s?\d{2})\b'),
    # German personal ID / Steueridentifikationsnummer: 11 digits starting 1-9
    "DE_ID": re.compile(r'\b([1-9]\d{10})\b'),
    # Spanish DNI/NIE: letter + 7 digits + letter, or X/Y/Z + 7 digits + letter
    "ES_DNI": re.compile(r'\b([0-9]{8}[A-HJ-NP-TV-Z]|[XYZ]\d{7}[A-HJ-NP-TV-Z])\b'),
    # Mexican RFC: 4 letters + 6 digits + 3 alphanumeric
    "MX_RFC": re.compile(r'\b([A-Z]{4}\d{6}[A-Z0-9]{3})\b'),
    # Mexican CURP: 18 alphanumeric
    "MX_CURP": re.compile(r'\b([A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d)\b', re.IGNORECASE),

    # ── Employment / Case IDs (Option D) ─────────────────────────────────
    # Employee ID: common formats E-NNNNNNN, EMP-NNNN, USR_NNNN
    "EMPLOYEE_ID": re.compile(
        r'\b(?:E|EMP|USR|ID|EMPL)[-_](\d{4,9})\b',
        re.IGNORECASE,
    ),
    # Case / reference numbers: common in legal and insurance
    "CASE_NUM": re.compile(
        r'\b(?:case|claim|ref|reference|docket|matter)\s*'
        r'(?:number|no\.?|#|id)?\s*[:\s#]*'
        r'([A-Z0-9][-A-Z0-9]{4,19})\b',
        re.IGNORECASE,
    ),
    # Invoice / order numbers
    "INVOICE_NUM": re.compile(
        r'\b(?:invoice|inv|order|po|purchase\s+order)\s*'
        r'(?:number|no\.?|#)?\s*[:\s#]*'
        r'([A-Z0-9][-A-Z0-9]{3,19})\b',
        re.IGNORECASE,
    ),

    # ── Date of birth in prose format (Option D) ──────────────────────────
    "DOB_PROSE": re.compile(
        r'\b(?:born|dob|date\s+of\s+birth)[:\s]*'
        r'((?:january|february|march|april|may|june|july|august|'
        r'september|october|november|december)\s+\d{1,2},?\s+\d{4}'
        r'|\d{1,2}\s+(?:january|february|march|april|may|june|july|august|'
        r'september|october|november|december)\s+\d{4})',
        re.IGNORECASE,
    ),

    # ── License plates (US common format) (Option D) ──────────────────────
    "LICENSE_PLATE": re.compile(
        r'\b(?:plate|license\s+plate|tag)[:\s#]*'
        r'([A-Z0-9]{2,3}[-\s]?[A-Z0-9]{3,4}[-\s]?[A-Z0-9]{0,3})\b',
        re.IGNORECASE,
    ),
}

# ── Address helpers ───────────────────────────────────────────────────────
US_STATE_ABBRS = {
    'AL','AK','AZ','AR','CA','CO','CT','DE','FL','GA','HI','ID','IL','IN',
    'IA','KS','KY','LA','ME','MD','MA','MI','MN','MS','MO','MT','NE','NV',
    'NH','NJ','NM','NY','NC','ND','OH','OK','OR','PA','RI','SC','SD','TN',
    'TX','UT','VT','VA','WA','WV','WI','WY','DC',
}

US_STATE_NAMES = {
    'alabama':'AL','alaska':'AK','arizona':'AZ','arkansas':'AR',
    'california':'CA','colorado':'CO','connecticut':'CT','delaware':'DE',
    'florida':'FL','georgia':'GA','hawaii':'HI','idaho':'ID',
    'illinois':'IL','indiana':'IN','iowa':'IA','kansas':'KS',
    'kentucky':'KY','louisiana':'LA','maine':'ME','maryland':'MD',
    'massachusetts':'MA','michigan':'MI','minnesota':'MN','mississippi':'MS',
    'missouri':'MO','montana':'MT','nebraska':'NE','nevada':'NV',
    'new hampshire':'NH','new jersey':'NJ','new mexico':'NM','new york':'NY',
    'north carolina':'NC','north dakota':'ND','ohio':'OH','oklahoma':'OK',
    'oregon':'OR','pennsylvania':'PA','rhode island':'RI',
    'south carolina':'SC','south dakota':'SD','tennessee':'TN','texas':'TX',
    'utah':'UT','vermont':'VT','virginia':'VA','washington':'WA',
    'west virginia':'WV','wisconsin':'WI','wyoming':'WY','district of columbia':'DC',
}

_STATES_PAT = '|'.join(sorted(US_STATE_ABBRS, key=len, reverse=True))

_ST = (
    r'Boulevard|Avenue|Terrace|Parkway|Highway|Circle|Street|Drive|Court|'
    r'Place|Lane|Road|Trail|Blvd\.?|Ave\.?|Pkwy|Terr\.?|Hwy|Cir\.?|'
    r'St\.?|Dr\.?|Ct\.?|Pl\.?|Ln\.?|Rd\.?|Trl\.?|Way'
)

_ADDR_RE = re.compile(
    r'\b(\d{1,6}'
    r'[ \t]+(?:[A-Za-z0-9]+[ \t]+){1,4}'
    r'(?:' + _ST + r')'
    r'(?:[ \t]+(?:Apartment|Apt|Suite|Ste|Unit|Bldg|Floor|#)[ \t]*[\w-]*)?'
    r'(?:[,\t ]+[A-Za-z]+(?:[ \t]+[A-Za-z]+){0,3})?'
    r'(?:[,\t ]+(?:' + _STATES_PAT + r'))?'
    r'(?:[,\t ]+\d{5}(?:-\d{4})?)?'
    r')',
    re.IGNORECASE,
)

# ALL-CAPS "LAST, FIRST" pattern
_LASTFIRST_CAPS = re.compile(r'\b([A-Z]{2,}),\s*([A-Z]{2,})\b')

# ── Boilerplate suppression ───────────────────────────────────────────────
_BOILERPLATE_PATTERNS = [
    re.compile(r'IF NOT COMPLETED.*?WILL BE RETURNED', re.IGNORECASE | re.DOTALL),
    re.compile(r"DON'?T SIGN.*?INCOMPLETE", re.IGNORECASE | re.DOTALL),
    re.compile(r'For Paperwork Reduction Act.*?(?:\n|$)', re.IGNORECASE),
    re.compile(r'OMB No\..*?(?:\n|$)', re.IGNORECASE),
    re.compile(r'Cat\. No\..*?(?:\n|$)', re.IGNORECASE),
    re.compile(r'Go to www\.irs\.gov.*?(?:\n|$)', re.IGNORECASE),
    re.compile(r'Signature\s*Date\s*Print Name', re.IGNORECASE | re.DOTALL),
    re.compile(r'IF NOT COMPLETED.*?BLANK OR INCOMPLETE', re.IGNORECASE | re.DOTALL),
]

_BAD_CHARS = set(string.punctuation) - {'-', "'", '.'}


# ─────────────────────────────────────────────
#  PASS 1 — FIELD-CONTEXT DEFINITIONS
# ─────────────────────────────────────────────

_FIELD_CONTEXTS = [
    # ══════════════════════════════════════════════════════════════════════
    #  W-2 / W-2c / W-2G — Wage & Tax Statements
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"employee'?s?\s+social\s+security\s+number", re.I),  "SSN",      1),
    (re.compile(r"employer\s+identification\s+number|employer.{0,5}EIN", re.I), "EIN", 1),
    (re.compile(r"employer'?s?\s+state\s+(?:id|identification|tax\s+id)", re.I), "STATE_EIN", 1),
    (re.compile(r"state\s+employer(?:'?s?)?\s+(?:id|account)", re.I), "STATE_EIN", 1),
    (re.compile(r"employer'?s?\s+(?:name,\s*)?address", re.I),        "ORG_ADDR", 4),
    (re.compile(r"employer'?s?\s+name[,\s]", re.I),                   "ORG",      1),
    (re.compile(r"employer'?s?\s+contact\s+person", re.I),            "PERSON",   1),
    (re.compile(r"employer'?s?\s+(?:telephone|phone)", re.I),          "PHONE",    1),
    (re.compile(r"employer'?s?\s+fax", re.I),                          "PHONE",    1),
    (re.compile(r"employer'?s?\s+email", re.I),                        "EMAIL",    1),
    (re.compile(r"employer'?s?\s+state\s+(?:id|identification)", re.I), "EIN",    1),
    (re.compile(r"\bstate\s+(?:id|identification)\s+(?:number|no\.?)", re.I), "EIN", 1),
    (re.compile(r"employee'?s?\s+first\s+name", re.I),                "PERSON",   3),
    (re.compile(r"employee'?s?\s+(?:name|last\s+name)", re.I),        "PERSON",   2),
    (re.compile(r"employee'?s?\s+address", re.I),                      "ADDRESS",  2),
    (re.compile(r"winner'?s?\s+(?:name|taxpayer\s+id|address)", re.I), "PERSON",  2),
    # ── W-4 / W-4P / W-4R ────────────────────────────────────────────────
    (re.compile(r"(?:your\s+)?first\s+name\s+and\s+middle\s+initial", re.I), "PERSON", 1),
    (re.compile(r"last\s+name\s*$", re.I),                              "PERSON",   1),
    (re.compile(r"(?:your\s+)?social\s+security\s+number", re.I),     "SSN",      1),
    (re.compile(r"(?:your\s+)?home\s+address", re.I),                  "ADDRESS",  2),
    (re.compile(r"city\s+or\s+town,\s*state", re.I),                   "ADDRESS",  1),
    # ── W-7 — ITIN Application ────────────────────────────────────────────
    (re.compile(r"name\s+(?:\(as\s+it\s+)?appears?\s+on\s+passport", re.I), "PERSON", 1),
    (re.compile(r"foreign\s+(?:tax|id)\s+(?:id|number)", re.I),        "ACCOUNT",  1),
    (re.compile(r"country\s+of\s+(?:birth|citizenship)", re.I),        "ACCOUNT",  1),
    (re.compile(r"date\s+of\s+birth", re.I),                           "DOB",      1),
    (re.compile(r"passport\s+(?:number|no\.?)", re.I),                 "ACCOUNT",  1),
    (re.compile(r"visa\s+(?:number|no\.?|type)", re.I),               "ACCOUNT",  1),
    (re.compile(r"college\s+or\s+university\s+name", re.I),           "PERSON",   2),
    # ── W-9 — Request for TIN ─────────────────────────────────────────────
    (re.compile(r"name\s+\(as\s+shown\s+on\s+(?:your\s+)?income\s+tax\s+return", re.I), "PERSON", 1),
    (re.compile(r"business\s+name.?disregarded\s+entity", re.I),       "PERSON",   2),
    # ── W-8BEN — Foreign Certificate ──────────────────────────────────────
    (re.compile(r"name\s+of\s+individual\s+(?:who\s+is\s+)?(?:the\s+)?beneficial\s+owner", re.I), "PERSON", 1),
    (re.compile(r"permanent\s+(?:residence\s+)?address", re.I),        "ADDRESS",  2),
    (re.compile(r"foreign\s+tax\s+identifying\s+(?:number|no\.?)", re.I), "ACCOUNT", 1),
    (re.compile(r"reference\s+number\(s\)", re.I),                    "ACCOUNT",  1),
    (re.compile(r"date\s+of\s+birth\s+\(mm-dd-yyyy\)", re.I),       "DOB",      1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 1040 / 1040-SR / 1040-NR / 1040-X
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"your\s+first\s+name\s+and\s+initial", re.I),       "PERSON",   2),
    (re.compile(r"(?:if\s+joint\s+return,\s+)?spouse'?s?\s+first\s+name", re.I), "PERSON", 2),
    (re.compile(r"your\s+social\s+security\s+number", re.I),          "SSN",      1),
    (re.compile(r"spouse'?s?\s+social\s+security\s+number", re.I),   "SSN",      1),
    (re.compile(r"home\s+address\s+\(number\s+and\s+street", re.I), "ADDRESS",  2),
    (re.compile(r"city,\s*town\s+or\s+post\s+office", re.I),         "ADDRESS",  1),
    (re.compile(r"(?:your\s+)?phone\s+(?:number|no\.?)", re.I),       "PHONE",    1),
    (re.compile(r"dependent'?s?\s+(?:first\s+name|name)", re.I),      "PERSON",   2),
    (re.compile(r"dependent'?s?\s+social\s+security\s+number", re.I), "SSN",     1),
    (re.compile(r"country\s+of\s+(?:citizenship|residence)", re.I),    "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  Schedule C — Profit/Loss from Business
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name\s+of\s+proprietor", re.I),                      "PERSON",   2),
    (re.compile(r"business\s+(?:name|address)", re.I),                  "ORG_ADDR", 2),
    (re.compile(r"employer\s+id\s+number\s+\(ein\)", re.I),          "EIN",      1),
    # ══════════════════════════════════════════════════════════════════════
    #  Schedule E — Rental/S-Corp/Partnership
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"(?:your\s+)?name\s+shown\s+on\s+return", re.I),    "PERSON",   2),
    (re.compile(r"address\s+of\s+(?:each\s+)?(?:rental\s+)?property", re.I), "ADDRESS", 2),
    (re.compile(r"name\s+of\s+(?:partnership|s\s+corporation|estate|trust)", re.I), "PERSON", 1),
    # ══════════════════════════════════════════════════════════════════════
    #  Schedule H — Household Employment
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name\s+of\s+household\s+employee", re.I),           "PERSON",   2),
    # ══════════════════════════════════════════════════════════════════════
    #  Schedule EIC — Earned Income Credit
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"qualifying\s+child'?s?\s+name", re.I),              "PERSON",   2),
    (re.compile(r"child'?s?\s+(?:social\s+security|ssn)", re.I),      "SSN",      1),
    (re.compile(r"child'?s?\s+year\s+of\s+birth", re.I),             "DOB",      1),
    # ══════════════════════════════════════════════════════════════════════
    #  1099 series
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"\bpayer'?s?\s+(?:name,\s*)?address", re.I),           "ORG_ADDR", 3),
    (re.compile(r"\bpayer'?s?\s+name[,\s]", re.I),                      "ORG",      1),
    (re.compile(r"payer'?s?\s+(?:federal\s+)?(?:id|tin|identification)", re.I), "EIN", 1),
    (re.compile(r"recipient'?s?\s+(?:name|identification|TIN)", re.I), "PERSON",  2),
    (re.compile(r"recipient'?s?\s+(?:street\s+)?address", re.I),      "ADDRESS",  2),
    (re.compile(r"account\s+number\s*(?:see\s+instructions)?", re.I), "ACCOUNT",  1),
    (re.compile(r"transferor'?s?\s+(?:name|address|TIN)", re.I),       "PERSON",   2),
    (re.compile(r"property\s+(?:address|description|location)", re.I),  "ADDRESS",  2),
    (re.compile(r"borrower'?s?\s+(?:name|address|TIN)", re.I),         "PERSON",   2),
    (re.compile(r"debtor'?s?\s+(?:name|address|TIN)", re.I),           "PERSON",   2),
    (re.compile(r"policyholder'?s?\s+(?:name|address|TIN)", re.I),     "PERSON",   2),
    (re.compile(r"insured'?s?\s+(?:name|TIN)", re.I),                  "PERSON",   2),
    (re.compile(r"beneficiary'?s?\s+(?:name|address|TIN)", re.I),      "PERSON",   2),
    (re.compile(r"(?:account\s+)?(?:participant|trustee)'?s?\s+(?:name|address|TIN)", re.I), "PERSON", 2),
    (re.compile(r"trust(?:ee)?'?s?\s+(?:EIN|employer\s+id)", re.I),   "EIN",      1),
    (re.compile(r"payee'?s?\s+(?:name|address|TIN)", re.I),            "PERSON",   2),
    (re.compile(r"payment\s+settlement\s+entity\s+name", re.I),       "PERSON",   1),
    (re.compile(r"participant'?s?\s+(?:name|address|TIN)", re.I),      "PERSON",   2),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 2848 — Power of Attorney
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"taxpayer\s+name\s+and\s+address", re.I),            "PERSON",   3),
    (re.compile(r"taxpayer'?s?\s+(?:name|identifying|id)", re.I),     "PERSON",   2),
    (re.compile(r"appointed\s+representative\s+(?:name|address)", re.I), "PERSON", 2),
    (re.compile(r"(?:representative'?s?\s+)?CAF\s+number", re.I),    "ACCOUNT",  1),
    (re.compile(r"(?:representative'?s?\s+)?PTIN", re.I),             "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 8821 — Tax Information Authorization
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"appointee'?s?\s+name\s+and\s+address", re.I),     "PERSON",   3),
    (re.compile(r"CAF\s+number", re.I),                                 "ACCOUNT",  1),
    (re.compile(r"fax\s+(?:number|no\.?)", re.I),                     "PHONE",    1),
    (re.compile(r"telephone\s+(?:number|no\.?)", re.I),               "PHONE",    1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 8879 / 8878 — e-file Authorization
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"taxpayer'?s?\s+name", re.I),                         "PERSON",   2),
    (re.compile(r"taxpayer'?s?\s+(?:ssn|social\s+security)", re.I),  "SSN",      1),
    (re.compile(r"spouse'?s?\s+(?:ssn|social\s+security)", re.I),    "SSN",      1),
    (re.compile(r"ERO'?s?\s+(?:name|PTIN|firm\s+name)", re.I),       "PERSON",   2),
    (re.compile(r"ERO'?s?\s+firm\s+(?:EIN|address)", re.I),          "EIN",      1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 2441 — Child/Dependent Care
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"(?:qualifying\s+)?person'?s?\s+name", re.I),       "PERSON",   2),
    (re.compile(r"care\s+provider'?s?\s+(?:name|address|EIN|TIN)", re.I), "ORG_ADDR", 2),
    (re.compile(r"qualifying\s+person'?s?\s+(?:ssn|social\s+security)", re.I), "SSN", 1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 8863 — Education Credits
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"student'?s?\s+(?:name|ssn|social)", re.I),          "PERSON",   2),
    (re.compile(r"student'?s?\s+social\s+security\s+number", re.I), "SSN",      1),
    (re.compile(r"name\s+of\s+(?:eligible\s+)?(?:educational\s+)?institution", re.I), "PERSON", 1),
    (re.compile(r"institution'?s?\s+(?:EIN|employer\s+id)", re.I),   "EIN",      1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 8962 — Premium Tax Credit (ACA)
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name\s+of\s+(?:covered\s+)?individual", re.I),     "PERSON",   2),
    (re.compile(r"(?:covered\s+)?individual'?s?\s+(?:ssn|date\s+of\s+birth)", re.I), "SSN", 1),
    (re.compile(r"marketplace\s+(?:identifier|EIN)", re.I),             "ACCOUNT",  1),
    (re.compile(r"policy\s+(?:number|issuer\s+EIN)", re.I),            "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 2555 — Foreign Earned Income
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"your\s+foreign\s+address", re.I),                    "ADDRESS",  2),
    (re.compile(r"name\s+of\s+employer", re.I),                        "PERSON",   1),
    (re.compile(r"employer'?s?\s+(?:foreign\s+)?address", re.I),      "ADDRESS",  2),
    (re.compile(r"employer'?s?\s+(?:u\.?s\.?\s+)?(?:EIN|federal\s+id)", re.I), "EIN", 1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 8938 — FATCA
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name\s+and\s+address\s+of\s+(?:financial\s+)?institution", re.I), "ORG_ADDR", 3),
    (re.compile(r"global\s+intermediary\s+identification", re.I),     "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  FinCEN 114 — FBAR
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"filer'?s?\s+(?:name|ssn|tin|date\s+of\s+birth)", re.I), "PERSON", 1),
    (re.compile(r"(?:financial\s+)?institution\s+(?:name|address)", re.I), "ORG_ADDR", 2),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 706 / 709 — Estate & Gift Tax
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"decedent'?s?\s+(?:first\s+name|last\s+name|ssn)", re.I), "PERSON", 1),
    (re.compile(r"name\s+of\s+executor", re.I),                        "PERSON",   2),
    (re.compile(r"executor'?s?\s+(?:address|ssn|tin)", re.I),          "ADDRESS",  2),
    (re.compile(r"name\s+of\s+donor", re.I),                           "PERSON",   2),
    (re.compile(r"donor'?s?\s+(?:ssn|address)", re.I),                 "PERSON",   1),
    (re.compile(r"(?:name\s+of\s+)?(?:donee|beneficiary|heir)", re.I), "PERSON",   2),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 9465 / 433-A / 433-D / 656 — Collection & OIC
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"taxpayer'?s?\s+(?:name|address|ssn)", re.I),         "PERSON",   2),
    (re.compile(r"spouse'?s?\s+(?:name|ssn)", re.I),                   "PERSON",   1),
    (re.compile(r"your\s+employer'?s?\s+name\s+and\s+address", re.I), "ORG_ADDR", 2),
    (re.compile(r"name\s+of\s+business", re.I),                        "PERSON",   1),
    # ══════════════════════════════════════════════════════════════════════
    #  Form 4506 / 4506-T — Transcript Requests
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name\s+shown\s+on\s+tax\s+return", re.I),          "PERSON",   2),
    (re.compile(r"second\s+(?:applicant'?s?\s+)?(?:name|ssn)", re.I), "PERSON",   1),
    (re.compile(r"current\s+(?:name,\s+)?address", re.I),              "ADDRESS",  2),
    (re.compile(r"previous\s+(?:last\s+name|address)", re.I),          "PERSON",   1),
    (re.compile(r"customer\s+file\s+number", re.I),                     "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  Tax Preparer fields (any form)
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name\s+of\s+preparer", re.I),                        "PERSON",   1),
    (re.compile(r"preparer'?s?\s+(?:ssn|ptin|firm\s+name)", re.I),   "ACCOUNT",  1),
    (re.compile(r"preparer'?s?\s+(?:address|phone)", re.I),            "ADDRESS",  1),
    (re.compile(r"firm'?s?\s+(?:name|ein|address)", re.I),             "ORG_ADDR", 2),
    # ══════════════════════════════════════════════════════════════════════
    #  Medical records
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"patient'?s?\s+(?:name|full\s+name)", re.I),        "PERSON",   2),
    (re.compile(r"patient\s+(?:id|identifier|number|#)", re.I),        "ACCOUNT",  1),
    (re.compile(r"medical\s+record\s+(?:number|no\.?|#)", re.I),     "ACCOUNT",  1),
    (re.compile(r"MRN[:\s#]", re.I),                                    "ACCOUNT",  1),
    (re.compile(r"date\s+of\s+(?:birth|service)", re.I),              "DOB",      1),
    (re.compile(r"physician|provider|doctor|attending", re.I),           "PERSON",   1),
    (re.compile(r"NPI[:\s#]", re.I),                                    "ACCOUNT",  1),
    (re.compile(r"insurance\s+(?:id|number|member\s+id)", re.I),      "ACCOUNT",  1),
    (re.compile(r"group\s+(?:number|id|#)", re.I),                     "ACCOUNT",  1),
    (re.compile(r"subscriber\s+(?:id|number)", re.I),                   "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  HR / Employment
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"employee\s+(?:id|number|#)", re.I),                  "ACCOUNT",  1),
    (re.compile(r"emergency\s+contact", re.I),                          "PERSON",   2),
    (re.compile(r"bank\s+account\s+(?:number|#)", re.I),              "ACCOUNT",  1),
    (re.compile(r"routing\s+(?:number|#)", re.I),                      "ACCOUNT",  1),
    (re.compile(r"direct\s+deposit", re.I),                            "ACCOUNT",  2),
    (re.compile(r"beneficiary", re.I),                                   "PERSON",   1),
    # ══════════════════════════════════════════════════════════════════════
    #  Legal / Contracts
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"(?:party|parties)\s+(?:name|names)", re.I),          "PERSON",   2),
    (re.compile(r"(?:plaintiff|defendant|claimant)", re.I),              "PERSON",   1),
    (re.compile(r"witness", re.I),                                       "PERSON",   1),
    (re.compile(r"attorney|counsel|lawyer", re.I),                       "PERSON",   1),
    (re.compile(r"bar\s+(?:number|#)", re.I),                          "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  Financial / Banking
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"account\s+(?:holder|owner|name)", re.I),             "PERSON",   2),
    (re.compile(r"client\s+(?:name|id)", re.I),                        "PERSON",   2),
    (re.compile(r"(?:credit|debit)\s+card\s+(?:number|#)", re.I),    "ACCOUNT",  1),
    (re.compile(r"IBAN[:\s#]", re.I),                                   "ACCOUNT",  1),
    (re.compile(r"SWIFT[:\s#]", re.I),                                 "ACCOUNT",  1),
    # ══════════════════════════════════════════════════════════════════════
    #  Generic catch-all (any labelled document)
    # ══════════════════════════════════════════════════════════════════════
    (re.compile(r"name[,\s]+address[,\s]+(?:and\s+)?zip(?:\s+code)?", re.I), "ORG_ADDR", 4),
    (re.compile(r"full\s+(?:legal\s+)?name", re.I),                   "PERSON",   2),
    (re.compile(r"(?:mailing\s+)?address", re.I),                      "ADDRESS",  2),
    (re.compile(r"(?:primary\s+)?(?:phone|telephone|mobile|cell)", re.I), "PHONE", 1),
    (re.compile(r"(?:social\s+security|\bSSN\b|\bTIN\b|taxpayer\s+id)", re.I), "SSN",     1),
    (re.compile(r"date\s+of\s+birth|(?:DOB|D\.O\.B\.)", re.I),    "DOB",      1),
    (re.compile(r"email\s+(?:address)?", re.I),                        "EMAIL",    1),
    (re.compile(r"(?:home|work|cell)\s+(?:phone|telephone|mobile)", re.I), "PHONE", 1),
    (re.compile(r"zip\s+(?:code|#)", re.I),                            "ADDRESS",  1),
    (re.compile(r"(?:street|city|state)\s+(?:address|name)", re.I),    "ADDRESS",  1),
]



# ─────────────────────────────────────────────
#  VALIDATION HELPERS
# ─────────────────────────────────────────────

# Words that should never be tagged as person names
_FP_WORDS = {
    # Calendar / time
    "january","february","march","april","may","june","july","august",
    "september","october","november","december",
    "monday","tuesday","wednesday","thursday","friday","saturday","sunday",
    # Tax / IRS abbreviations
    "ein","ssn","tin","itin","caf","ptin","omb","irs","llc","inc","corp",
    "ltd","dba","aka","nos","no","num","ref","suf","amt","adj",
    "schedule","federal","amended","form","page","total","gross","net",
    "none","n/a","yes","no","na","see","and","the","of","or","at",
    "in","on","to","for","with","from","per",
    # Medical abbreviations that look like names
    "mrn","npi","icd","cpt","hmo","ppo","rx","dob","md","do","rn","pa",
    "np","pt","ot","st","er","icu","ems","dme","hcpcs",
    # Financial abbreviations
    "iban","swift","aba","bic","routing","ach","eft","wire","atm",
    "apr","apy","ltv","dti","fico",
    # HR abbreviations
    "hr","pto","fmla","cobra","erisa","401k","w2","w4","i9",
    # Legal abbreviations
    "esq","jd","llm","dba","vs","et","al","re","cc","bcc",
    # Direction / location words often tagged as names
    "north","south","east","west","central","upper","lower","inner","outer",
    # Generic document words
    "total","subtotal","balance","amount","date","time","number","code",
    "type","status","note","notes","comments","description","remarks",
    "attention","attn","subject","regarding","re",
    # Insurance / benefits
    "insurance","medicare","medicaid","tricare","champva",
    # Common false positives from NER
    "next","previous","dirección","correo","teléfono","cliente","nombre",
    # Form label words that get picked up as names
    "bank","work","home","cell","mobile","fax","primary","secondary",
    "emergency","mailing","billing","account","routing",
    "email","phone","address","contact","name","date","signature",
    # Legal words that trail after names
    "case","bar","docket","matter","plaintiff","defendant","vs",
}

# Job titles / roles that trail after names — strip these
_TITLE_WORDS = {
    "managing","member","manager","director","officer","president",
    "secretary","treasurer","partner","principal","owner","sole",
    "executive","chairman","vice","general","limited","registered",
    "authorized","representative","agent","trustee","executor",
    "beneficiary","fiduciary","grantor","position","title","role",
    "senior","junior","lead","staff","associate","analyst","consultant",
    "coordinator","specialist","supervisor","administrator","supervisor",
    "engineer","developer","architect","designer","technician",
    "physician","doctor","nurse","therapist","counselor","pharmacist",
    "attorney","lawyer","counsel","paralegal","notary",
    "ceo","cfo","coo","cto","cmo","vp","svp","evp","avp",
    "md","do","phd","jd","cpa","cfa","cfp","rn","np","pa",
}


def _is_valid_name_token(token: str) -> bool:
    # Strip trailing punctuation (commas, semicolons, colons) that appear
    # when names are followed by labels: "James Wong, Bar #..."
    t = token.strip().rstrip('.,;:')
    if not t or not t[0].isalpha():
        return False
    if t[0].islower():
        return False
    if any(c.isdigit() for c in t):
        return False
    cleaned = t.rstrip('.')
    if any(c in _BAD_CHARS for c in cleaned):
        return False
    if t.lower().rstrip('.') in _FP_WORDS:
        return False
    if t.lower() in _TITLE_WORDS:
        return False
    if len(t) < 2:
        return False
    return True


def _clean_person_entity(raw: str) -> str:
    """
    Clean a raw entity string:
    - Strip trailing job title / FP words
    - Collapse duplicated name sequences:
        "Tammy Tammy Allen Allen" → "Tammy Allen"
        "John Smith John Smith"   → "John Smith"
        "A B A B"                 → "A B"
    """
    words = raw.strip().split()
    # Strip trailing title/FP words
    while words and (words[-1].lower().rstrip('.') in _FP_WORDS or
                     words[-1].lower() in _TITLE_WORDS):
        words = words[:-1]
    if not words:
        return raw.strip()

    # Collapse repeated subsequences — find the shortest period that tiles the list
    n = len(words)
    # Try each possible period length from 1 to n//2
    for period in range(1, n // 2 + 1):
        # Check if repeating words[:period] covers words
        # e.g. period=2, words=["Tammy","Tammy","Allen","Allen"]
        # Tile: ["Tammy","Allen","Tammy","Allen"] — doesn't match
        # For "Tammy Tammy Allen Allen": period=1 checks ["Tammy"]*4 — no
        # Try: for each start position, check if words == words[:period] * (n//period)
        if n % period == 0:
            tile = words[:period] * (n // period)
            if tile == words:
                words = words[:period]
                break
        # Also try: words arranged as AABB → deduplicate each unique token
        # "Tammy Tammy Allen Allen" → unique in order = ["Tammy","Allen"]
    else:
        # No exact tiling found — try deduplication by keeping first occurrence
        # of each token in order (handles "Tammy Tammy Allen Allen" via AABB)
        seen: set[str] = set()
        deduped = []
        for w in words:
            if w not in seen:
                seen.add(w)
                deduped.append(w)
        # Only use deduped if it's shorter AND the original was repetitive
        if len(deduped) < len(words) and len(deduped) <= 4:
            words = deduped

    return " ".join(words)


def _in_boilerplate(start: int, end: int, text: str) -> bool:
    for pat in _BOILERPLATE_PATTERNS:
        for m in pat.finditer(text):
            if m.start() <= start and end <= m.end():
                return True
    return False


def _find_values_section(text: str) -> str:
    """
    Return the portion of text most likely to contain filled-in values,
    stripping form label lines. Two strategies:
    1. Footer-based split (Cat. No., Privacy Act) — forms like 8821
    2. Label-line filtering — forms like W-2 where labels/values interleave
    """
    footer_pats = [
        re.compile(r'Cat\.\s*No\.', re.IGNORECASE),
        re.compile(r'Form\s+\d{4}\s*\(Rev\.', re.IGNORECASE),
        re.compile(r'For\s+Privacy\s+Act', re.IGNORECASE),
        re.compile(r'Paperwork\s+Reduction\s+Act\s+Notice', re.IGNORECASE),
    ]
    lines = text.split('\n')
    n = len(lines)
    if n >= 20:
        last_footer = -1
        for i, line in enumerate(lines):
            for pat in footer_pats:
                if pat.search(line):
                    last_footer = i
                    break
        if last_footer > 0 and last_footer < n - 5:
            values_text = '\n'.join(lines[last_footer + 1:])
            if len(values_text.strip()) > 20:
                return values_text

    label_line_pat = re.compile(
        r'^(?:'
        r'[a-z]\s+(?:Employee|Employer|Taxpayer|Payer|Recipient|Patient)'
        r'|[0-9]{1,2}[a-z]?\s+[A-Za-z]'
        r'|(?:OMB|For\s+Official|Department|Internal\s+Revenue'
        r'|Go\s+to\s+www|Don\'?t\s+sign|Make\s+a\s+copy'
        r'|File\s+this|See\s+the|General\s+Instructions'
        r'|Copy\s+[A-Z]|This\s+information)'
        r')',
        re.IGNORECASE,
    )
    value_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if label_line_pat.match(stripped):
            continue
        if len(stripped) > 120 and re.search(
                r'\binstruction|information|purposes?\b', stripped, re.IGNORECASE):
            continue
        value_lines.append(stripped)

    filtered = '\n'.join(value_lines)
    if len(filtered) < len(text) * 0.85:
        return filtered
    return text


def _find_value_span(
    text: str, label_end: int, num_lines: int
) -> Optional[tuple[int, int]]:
    """
    Find the span of value text following a field label.
    Skips blank lines, captures up to num_lines non-empty lines.
    Returns (start, end) or None.
    """
    pos = label_end
    while pos < len(text) and text[pos] != '\n':
        pos += 1
    pos += 1

    lines_captured = 0
    value_start: Optional[int] = None
    value_end:   Optional[int] = None

    while pos < len(text) and lines_captured < num_lines:
        line_start = pos
        while pos < len(text) and text[pos] != '\n':
            pos += 1
        line = text[line_start:pos].strip()
        pos += 1

        if not line:
            continue

        # Stop at lines that contain email addresses or are clearly contact/label lines
        if '@' in line:
            break
        if re.match(r'^(?:email|phone|mobile|fax|account|routing|'
                    r'contact|insurance|mrn|npi)\s*:', line, re.IGNORECASE):
            break

        is_label = (
            line.endswith(':') or
            re.match(r'^[a-z]\s+', line, re.IGNORECASE) or
            (re.match(r'^\d{1,2}\s+[A-Za-z]', line) and
             not re.match(r'^\d{4,}', line)) or
            re.match(
                r'^[A-Za-z][A-Za-z0-9]*\s+'
                r'(?:name|number|address|wages|tax|telephone|fax|'
                r'email|phone|account|contact|routing|id|identifier)',
                line, re.IGNORECASE,
            ) or
            # Lines starting with common label keywords followed by colon
            re.match(r'^(?:email|phone|mobile|fax|account|routing|'
                     r'contact|insurance|routing|mrn|npi)\s*:', line, re.IGNORECASE)
        )
        if is_label and value_start is not None:
            break

        actual_start = text.find(line, line_start - 1)
        if actual_start == -1:
            actual_start = line_start
        if value_start is None:
            value_start = actual_start
        value_end = actual_start + len(line)
        lines_captured += 1

    if value_start is None:
        return None
    return value_start, value_end


# ─────────────────────────────────────────────
#  LUHN CHECK (credit cards)
# ─────────────────────────────────────────────

def _join_split_fragments(text: str) -> str:
    """
    Join lines that are clearly mid-word/mid-value fragments caused by
    PDF column overflow. Forms like 8821 store values that spill across
    lines, producing fragments like:
      " LLC"            — suffix of company name (space-prefixed)
      "+19176" / "706R" — phone/CAF split across lines
      "rado-Niles Rd."  — mid-word hyphen break
      " City, CA 94587" — space-prefixed city continuation
    """
    _SUFFIXES = frozenset(['LLC', 'Inc', 'Corp', 'Ltd', 'Jr', 'Sr', 'II', 'III', 'IV',
                           'PC', 'PA', 'LLP', 'PLLC', 'DBA', 'NA', 'FSB'])
    lines = text.split('\n')
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        while i + 1 < len(lines):
            nxt = lines[i + 1]
            stripped = line.rstrip()
            nxt_stripped = nxt.strip()
            merge = False

            if not nxt_stripped:
                break
            # Space-prefixed continuation
            if nxt.startswith(' ') and nxt_stripped:
                merge = True
            # Hyphen word-break
            elif stripped.endswith('-') and nxt_stripped and nxt_stripped[0].isalpha():
                merge = True
            # Short digit-prefix followed by more digits (split phone/CAF)
            elif (re.match(r'^[+\d]{2,8}$', stripped.strip()) and
                  re.match(r'^\d', nxt_stripped)):
                merge = True
            # Known business suffix on next line
            elif nxt_stripped in _SUFFIXES:
                merge = True
            # Very short prev line + lowercase start next (mid-word)
            elif (nxt_stripped and nxt_stripped[0].islower() and
                  len(stripped.strip()) < 12 and len(nxt_stripped) < 25):
                merge = True

            if merge:
                line = stripped + nxt_stripped
                i += 1
            else:
                break
        result.append(line)
        i += 1
    return '\n'.join(result)


# ─────────────────────────────────────────────
#  LUHN CHECK (credit cards)
# ─────────────────────────────────────────────

def _luhn(n: str) -> bool:
    digits = [int(c) for c in re.sub(r'\D', '', n)]
    odd_total = sum(digits[-1::-2])
    even_total = sum(sum(divmod(d * 2, 10)) for d in digits[-2::-2])
    return (odd_total + even_total) % 10 == 0


# ─────────────────────────────────────────────
#  MAIN DETECTION FUNCTION
# ─────────────────────────────────────────────

def detect_pii(
    text: str,
    registry: EntityRegistry,
    fname: str = "",
    page: int = 0,
) -> list[PIIHit]:

    hits: list[PIIHit] = []
    occupied: list[tuple[int, int]] = []
    label_spans: list[tuple[int, int]] = []

    # ── Normalise ─────────────────────────────────────────────────────────
    # Join adjacent short capitalised lines (e.g. W-2 first/last name boxes)
    def _normalise(t: str) -> str:
        lines = t.split('\n')
        out = []
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            if (stripped and len(stripped) <= 30 and
                    not re.search(r'\d', stripped) and
                    not re.search(
                        r'\b(?:employer|employee|payer|recipient|taxpayer|'
                        r'social|security|identification|address|wages|tax|'
                        r'telephone|fax|email|date|suff|initial|patient|'
                        r'physician|provider|insurance|routing|account|'
                        r'emergency|beneficiary|witness|attorney)\b',
                        stripped, re.IGNORECASE) and
                    i + 1 < len(lines)):
                nxt = lines[i+1].strip()
                if (nxt and len(nxt) <= 30 and
                        not re.search(r'\d', nxt) and
                        not re.search(
                            r'\b(?:employer|employee|payer|recipient|taxpayer|'
                            r'social|security|identification|address|wages|tax|'
                            r'telephone|fax|email|date|suff|initial|patient|'
                            r'physician|provider|insurance|routing|account)\b',
                            nxt, re.IGNORECASE) and
                        all(w[0].isupper() for w in stripped.split() if w) and
                        all(w[0].isupper() for w in nxt.split() if w)):
                    out.append(stripped + ' ' + nxt)
                    i += 2
                    continue
            out.append(re.sub(r'[ \t]{3,}', ' ', line))
            i += 1
        return '\n'.join(out)

    text = _normalise(text)

    def overlaps(s: int, e: int) -> bool:
        return any(not (e <= a or s >= b) for a, b in occupied)

    def overlaps_label(s: int, e: int) -> bool:
        return any(not (e <= a or s >= b) for a, b in label_spans)

    def add(s: int, e: int, ptype: str, orig: str, pseudo: str,
            confidence: str = "high") -> bool:
        orig_clean = orig.strip()
        if not orig_clean:
            return False
        if overlaps(s, e):
            return False
        if _in_boilerplate(s, e, text):
            return False
        hits.append(PIIHit(s, e, ptype, orig_clean, pseudo,
                           file=fname, page=page, confidence=confidence))
        occupied.append((s, e))
        return True

    # ── Pre-process: join split fragments ────────────────────────────────
    # PDF column overflow creates continuation lines ("+19176" / "706R").
    # Join them before any pattern matching so numbers/names are intact.
    text = _join_split_fragments(text)

    # ── Identify the values section upfront ──────────────────────────────
    # For forms like 8821 where labels come first and values come after
    # the footer, we know where the "real data" starts. Field contexts
    # should only fire when the value they'd capture is WITHIN this section.
    values_section = _find_values_section(text)
    values_offset = text.find(values_section.lstrip()) if values_section != text else 0
    # Classify once upfront; used throughout to activate domain-specific
    # contexts and adjust sensitivity.

    classification = classify_document(text)
    doc_type = classification.doc_type

    # Build the field-context list for this document:
    # universal contexts + domain-specific contexts
    active_contexts = list(_FIELD_CONTEXTS)
    if doc_type in DOMAIN_FIELD_CONTEXTS:
        active_contexts = DOMAIN_FIELD_CONTEXTS[doc_type] + active_contexts

    # ─────────────────────────────────────────
    #  PASS 1 — FIELD-CONTEXT
    # ─────────────────────────────────────────

    _LABEL_INDICATORS = re.compile(
        r'\b(?:check\s+if|telephone\s+no|fax\s+no|caf\s+no|ptin\s*$|'
        r'name\s+and\s+address|notices\s+and\s+communications|'
        r'taxpayer\s+identification|copies\s+of|sent\s+copies|'
        r'received\s+by|for\s+irs\s+use|print\s+name|sign\s+here|'
        r'date\s*$|title\s*\(|function\s*$)\b',
        re.IGNORECASE,
    )

    # Track which label positions have already been handled.
    # When multiple patterns match the same label text at the same position,
    # only the first (highest-priority) one fires — prevents duplicate/partial hits.
    _handled_label_positions: set[tuple[int, int]] = set()

    for label_pat, pii_type, n_lines in active_contexts:
        for lm in label_pat.finditer(text):
            label_end = lm.end()
            lm_text = lm.group(0)

            # Skip if a field context already handled this exact label position
            label_key = (lm.start(), lm.end())
            if label_key in _handled_label_positions:
                continue
            is_short = len(lm_text.strip()) <= 5
            if is_short:
                before = text[lm.start()-1:lm.start()] if lm.start() > 0 else " "
                after  = text[lm.end():lm.end()+1] if lm.end() < len(text) else " "
                if before.isalpha() or after.isalpha():
                    pass
                else:
                    label_spans.append((lm.start(), lm.end()))
            else:
                label_spans.append((lm.start(), lm.end()))

            span = _find_value_span(text, label_end, n_lines)
            if span is None:
                continue
            vs, ve = span
            if overlaps(vs, ve):
                continue
            value_text = text[vs:ve].strip()
            if not value_text or len(value_text) < 2:
                continue
            if _LABEL_INDICATORS.search(value_text):
                continue

            # Mark this label position as handled — no other context should fire on it
            _handled_label_positions.add(label_key)

            # On footer-split forms (8821, etc.), reject values that fall entirely
            # within the label/instructions section (before the values section).
            # This prevents "Daytime telephone number" from capturing label text.
            if values_offset > 0 and ve < values_offset:
                continue

            if pii_type == "SSN":
                m = PATTERNS["SSN"].search(value_text) or PATTERNS["ITIN"].search(value_text)
                if m:
                    grp = m.group(1) if m.lastindex else m.group(0)
                    abs_s = vs + value_text.find(grp)
                    add(abs_s, abs_s + len(grp), "SSN", grp,
                        registry.pseudonym_for_ssn(grp))

            elif pii_type in ("EIN", "STATE_EIN"):
                m = PATTERNS["EIN"].search(value_text) or \
                    PATTERNS["STATE_EIN"].search(value_text)
                if m:
                    grp = m.group(1) if m.lastindex else m.group(0)
                    abs_s = vs + value_text.find(grp)
                    add(abs_s, abs_s + len(grp), "EIN", grp,
                        registry.pseudonym_for_ein(grp))

            elif pii_type == "PHONE":
                m = PATTERNS["PHONE"].search(value_text)
                if m:
                    raw = m.group(0).strip()
                    if len(re.sub(r'\D', '', raw)) >= 7:
                        abs_s = vs + value_text.find(raw)
                        add(abs_s, abs_s + len(raw), "PHONE", raw,
                            registry.pseudonym_for_phone(raw))

            elif pii_type == "DOB":
                m = PATTERNS["DOB"].search(value_text)
                if m:
                    abs_s = vs + value_text.find(m.group(1))
                    add(abs_s, abs_s + len(m.group(1)), "DOB",
                        m.group(1), registry.pseudonym_for_dob(m.group(1)))

            elif pii_type == "EMAIL":
                m = PATTERNS["EMAIL"].search(value_text)
                if m:
                    abs_s = vs + value_text.find(m.group(0))
                    add(abs_s, abs_s + len(m.group(0)), "EMAIL",
                        m.group(0), registry.pseudonym_for_email(m.group(0)))

            elif pii_type == "ACCOUNT":
                matched = False
                for pat_name in ("MRN", "NPI", "ROUTING", "ACCOUNT", "CAF",
                                 "PTIN", "PASSPORT", "DRIVER_LICENSE",
                                 "CREDIT_CARD", "IBAN"):
                    m = PATTERNS[pat_name].search(value_text)
                    if m:
                        grp = (m.group(1) if m.lastindex else m.group(0)).strip()
                        abs_s = vs + value_text.find(grp)
                        add(abs_s, abs_s + len(grp), "ACCOUNT", grp,
                            registry.pseudonym_for_account(grp))
                        matched = True
                        break
                if not matched:
                    # Fallback: use first token of value_text as the ID.
                    # Requires the token to contain at least one digit OR
                    # be a known ID format (uppercase + digits pattern).
                    # This prevents plain words like "file" being tagged as ACCOUNT.
                    first_token = value_text.strip().split()[0] if value_text.strip() else ""
                    looks_like_id = bool(
                        first_token and len(first_token) >= 3 and
                        re.match(r'^[A-Za-z0-9]', first_token) and
                        (re.search(r'\d', first_token) or        # contains digit
                         re.match(r'^[A-Z]{2,}$', first_token) or  # all-caps abbrev
                         re.match(r'^[A-Z]\d', first_token))      # letter+digit prefix
                    )
                    if looks_like_id:
                        abs_s = vs + value_text.find(first_token)
                        add(abs_s, abs_s + len(first_token), "ACCOUNT",
                            first_token, registry.pseudonym_for_account(first_token))

            elif pii_type == "PERSON":
                lines = [l.strip() for l in value_text.split('\n') if l.strip()]
                if not lines:
                    continue

                # Join consecutive short non-address name lines.
                # PDFs often store "John" and "Smith" as separate text objects
                # → _find_value_span captures "John\n\nSmith" → lines = ["John", "Smith"]
                # We need to detect that lines[0] and lines[1] are both name
                # tokens (not an address) and join them.
                name_lines = []
                addr_lines = []
                for ln in lines:
                    tokens = [t for t in ln.split() if _is_valid_name_token(t)]
                    is_addr = bool(_ADDR_RE.search(ln)) or bool(re.search(
                        r'\b(?:' + '|'.join(sorted(US_STATE_ABBRS)) + r')\b', ln))
                    if not is_addr and tokens and len(ln) < 60:
                        name_lines.append(ln)
                    else:
                        addr_lines.append(ln)
                        # Once we hit an address/non-name line, rest is address
                        addr_lines.extend(lines[lines.index(ln) + 1:])
                        break

                if not name_lines:
                    continue

                # Combine all name lines into one string for token extraction
                full_name_text = " ".join(name_lines)
                name_tokens = [t for t in full_name_text.split()
                               if _is_valid_name_token(t)]
                if not name_tokens:
                    continue

                # Find the span in the original text — the name may span
                # multiple lines with blank lines between each word.
                # Build a pattern that matches across any whitespace.
                name_pat = re.compile(
                    r'(?<![A-Za-z])' +
                    r'\s{0,5}'.join(re.escape(t.rstrip('.,;:')) for t in name_tokens) +
                    r'(?![A-Za-z])',
                    re.IGNORECASE,
                )
                name_m = name_pat.search(text, vs)
                if name_m:
                    name_pos = name_m.start()
                    name_end_pos = name_m.end()
                    name_original = name_m.group(0).strip()
                else:
                    # Fall back to finding the first line
                    name_pos = text.find(name_lines[0], vs)
                    if name_pos == -1:
                        name_pos = vs
                    name_end_pos = name_pos + len(name_lines[0])
                    name_original = name_lines[0]

                name = " ".join(name_tokens)
                if len(name_tokens) >= 2:
                    f, l = registry.pseudonym_for_name(
                        name_tokens[0], " ".join(name_tokens[1:]))
                    pseudo = f"{f} {l}"
                else:
                    pseudo = registry.pseudonym_for_single_name(name_tokens[0])
                add(name_pos, name_end_pos, "PERSON", name_original, pseudo)

                # Remaining lines: address
                if addr_lines:
                    addr_text = "\n".join(addr_lines)
                    addr_pos = text.find(addr_lines[0], name_end_pos)
                    if addr_pos != -1 and _ADDR_RE.search(addr_text):
                        addr_end = addr_pos + len(addr_text)
                        state = "CA"
                        for abbr in US_STATE_ABBRS:
                            if re.search(r'\b' + abbr + r'\b', addr_text):
                                state = abbr
                                break
                        try:
                            parsed, _ = usaddress.tag(addr_text)
                            st = parsed.get("StateName", "")
                            if st:
                                state = st
                        except Exception:
                            pass
                        add(addr_pos, addr_end, "ADDRESS", addr_text,
                            registry.pseudonym_for_address(addr_text, state))

            elif pii_type in ("ORG", "ORG_ADDR"):
                lines = [l.strip() for l in value_text.split('\n') if l.strip()]
                if not lines:
                    continue
                org_line = lines[0]
                org_pos = text.find(org_line, vs)
                if org_pos == -1:
                    org_pos = vs
                org_tokens = [t for t in org_line.split()
                              if _is_valid_name_token(t)]
                org_clean = " ".join(org_tokens) if org_tokens else org_line
                f_name, l_name = registry.pseudonym_for_name(org_clean, "Corp")
                add(org_pos, org_pos + len(org_line),
                    "PERSON", org_line, f"{f_name} {l_name}")

                if pii_type == "ORG_ADDR" and len(lines) > 1:
                    addr_lines_raw = lines[1:]
                    addr_lines_clean = []
                    for aln in addr_lines_raw:
                        if re.match(
                            r"^(?:employer'?s?|employee'?s?|payer'?s?|recipient'?s?"
                            r"|your\s|spouse'?s?|taxpayer'?s?|appointee'?s?"
                            r"|client\s|for\s+official|omb\s|[a-z]\s+\w)",
                            aln, re.IGNORECASE
                        ):
                            break
                        addr_lines_clean.append(aln)
                    if addr_lines_clean:
                        addr_text = "\n".join(addr_lines_clean)
                        addr_pos = text.find(addr_lines_clean[0],
                                             org_pos + len(org_line))
                        if addr_pos != -1:
                            addr_end = addr_pos + len(addr_text)
                            state = "CA"
                            for abbr in US_STATE_ABBRS:
                                if re.search(r'\b' + abbr + r'\b', addr_text):
                                    state = abbr
                                    break
                            try:
                                parsed, _ = usaddress.tag(addr_text)
                                st = parsed.get("StateName", "")
                                if st:
                                    state = st
                            except Exception:
                                pass
                            add(addr_pos, addr_end, "ADDRESS", addr_text,
                                registry.pseudonym_for_address(addr_text, state))

            elif pii_type == "ADDRESS":
                addr_lines = []
                for ln in value_text.split('\n'):
                    ln = ln.strip()
                    if not ln:
                        continue
                    if re.match(
                        r"^(?:employer'?s?|employee'?s?|payer'?s?|recipient'?s?"
                        r"|your\s|spouse'?s?|taxpayer'?s?|appointee'?s?"
                        r"|client\s|for\s+official|omb\s|[a-z]\s+\w)",
                        ln, re.IGNORECASE
                    ):
                        break
                    if re.match(r'^[a-z]\s+\w', ln, re.IGNORECASE):
                        break
                    addr_lines.append(ln)
                if not addr_lines:
                    continue
                addr_value = '\n'.join(addr_lines)
                first_line_pos = text.find(addr_lines[0], vs)
                if first_line_pos == -1:
                    first_line_pos = vs
                last_line_end = first_line_pos + len(addr_value)
                state = "CA"
                for abbr in US_STATE_ABBRS:
                    if re.search(r'\b' + abbr + r'\b', addr_value):
                        state = abbr
                        break
                try:
                    parsed, _ = usaddress.tag(addr_value)
                    st = parsed.get("StateName", "")
                    if st:
                        state = st
                except Exception:
                    pass
                add(first_line_pos, last_line_end, "ADDRESS", addr_value,
                    registry.pseudonym_for_address(addr_value, state))

    # ─────────────────────────────────────────
    #  PASS 2 — REGEX (universal format-based)
    # ─────────────────────────────────────────

    # Normalise phone-splitting newlines
    text_rx = re.sub(r'(?<=\d)\n(?=\d)', '-', text)
    text_rx = re.sub(r'\)\n(?=\d)', ') ', text_rx)

    for m in PATTERNS["SSN"].finditer(text_rx):
        add(m.start(), m.end(), "SSN", m.group(1),
            registry.pseudonym_for_ssn(m.group(1)))

    for m in PATTERNS["ITIN"].finditer(text_rx):
        add(m.start(), m.end(), "SSN", m.group(1),
            registry.pseudonym_for_ssn(m.group(1)))

    for m in PATTERNS["EIN"].finditer(text_rx):
        add(m.start(), m.end(), "EIN", m.group(1),
            registry.pseudonym_for_ein(m.group(1)))

    # State EIN — only when "state" nearby
    for m in PATTERNS["STATE_EIN"].finditer(text_rx):
        raw = m.group(1)
        prefix = text_rx[max(0, m.start()-60):m.start()].lower()
        if re.search(r'\bstate\b', prefix):
            add(m.start(), m.end(), "EIN", raw,
                registry.pseudonym_for_ein(raw))

    for m in PATTERNS["EMAIL"].finditer(text_rx):
        add(m.start(), m.end(), "EMAIL", m.group(0),
            registry.pseudonym_for_email(m.group(0)))

    seen_phone_digits: set[str] = set()
    for m in PATTERNS["PHONE"].finditer(text_rx):
        raw = m.group(0).strip()
        digits = re.sub(r'\D', '', raw)
        if len(digits) < 7:
            continue
        if digits in seen_phone_digits:
            continue
        seen_phone_digits.add(digits)
        canonical = re.sub(r'\s+', ' ', raw)
        add(m.start(), m.start() + len(raw), "PHONE", canonical,
            registry.pseudonym_for_phone(canonical))

    for m in PATTERNS["DOB"].finditer(text_rx):
        add(m.start(), m.end(), "DOB", m.group(1),
            registry.pseudonym_for_dob(m.group(1)))

    # Date ranges — both dates in a range (e.g. tax year 01/01/2024–12/31/2024)
    for m in PATTERNS["DATE_RANGE"].finditer(text_rx):
        d1, d2 = m.group(1), m.group(2)
        # Add both dates
        add(m.start(1), m.start(1) + len(d1), "DOB", d1,
            registry.pseudonym_for_dob(d1))
        add(m.start(2), m.start(2) + len(d2), "DOB", d2,
            registry.pseudonym_for_dob(d2))

    # Credit card — require Luhn check to avoid false positives
    for m in PATTERNS["CREDIT_CARD"].finditer(text_rx):
        raw = m.group(1)
        if _luhn(raw):
            add(m.start(), m.end(), "ACCOUNT", raw,
                registry.pseudonym_for_account(raw))

    # IBAN
    for m in PATTERNS["IBAN"].finditer(text_rx):
        raw = m.group(1).replace(' ', '')
        if len(raw) >= 15:
            add(m.start(), m.end(), "ACCOUNT", m.group(1),
                registry.pseudonym_for_account(raw))

    # Routing number (9 digits with label)
    for m in PATTERNS["ROUTING"].finditer(text_rx):
        raw = m.group(1)
        add(m.start(), m.end(), "ACCOUNT", raw,
            registry.pseudonym_for_account(raw))

    # Account numbers (with label)
    for m in PATTERNS["ACCOUNT"].finditer(text_rx):
        raw = m.group(1)
        ds = m.start() + m.group(0).index(raw)
        add(ds, ds + len(raw), "ACCOUNT", raw,
            registry.pseudonym_for_account(raw))

    # CAF and PTIN
    for m in PATTERNS["CAF"].finditer(text_rx):
        raw = m.group(1)
        add(m.start(), m.end(), "ACCOUNT", raw,
            registry.pseudonym_for_account(re.sub(r'\s', '', raw)))

    for m in PATTERNS["PTIN"].finditer(text_rx):
        raw = m.group(1)
        add(m.start(), m.end(), "ACCOUNT", raw,
            registry.pseudonym_for_account(raw))

    # NPI (healthcare provider ID, 10 digits)
    for m in PATTERNS["NPI"].finditer(text_rx):
        raw = re.sub(r'\D', '', m.group(0))
        if len(raw) == 10:
            add(m.start(), m.end(), "ACCOUNT", m.group(0).strip(),
                registry.pseudonym_for_account(raw))

    # Medical record numbers
    for m in PATTERNS["MRN"].finditer(text_rx):
        raw = m.group(1)
        add(m.start(), m.end(), "ACCOUNT", m.group(0).strip(),
            registry.pseudonym_for_account(raw))

    # Passport (with label)
    for m in PATTERNS["PASSPORT"].finditer(text_rx):
        raw = m.group(1)
        add(m.start(), m.end(), "ACCOUNT", raw,
            registry.pseudonym_for_account(raw))

    # Driver's license (with label)
    for m in PATTERNS["DRIVER_LICENSE"].finditer(text_rx):
        raw = m.group(1)
        add(m.start(), m.end(), "ACCOUNT", raw,
            registry.pseudonym_for_account(raw))

    # IP address
    for m in PATTERNS["IP_ADDRESS"].finditer(text_rx):
        raw = m.group(1)
        parts = [int(p) for p in raw.split('.')]
        # Skip non-routable ranges
        if parts[0] in (0, 127) or (parts[0] == 10) or \
           (parts[0] == 172 and 16 <= parts[1] <= 31) or \
           (parts[0] == 192 and parts[1] == 168):
            continue
        if all(0 <= p <= 255 for p in parts):
            fake_ip = f"{fake_int(1,223)}.{fake_int(0,255)}.{fake_int(0,255)}.{fake_int(1,254)}"
            add(m.start(), m.end(), "ACCOUNT", raw,
                registry.pseudonym_for_account(raw))

    # IP address
    for m in PATTERNS["IP_ADDRESS"].finditer(text_rx):
        raw = m.group(1)
        parts = [int(p) for p in raw.split('.')]
        # Skip non-routable ranges
        if parts[0] in (0, 127) or (parts[0] == 10) or \
           (parts[0] == 172 and 16 <= parts[1] <= 31) or \
           (parts[0] == 192 and parts[1] == 168):
            continue
        if all(0 <= p <= 255 for p in parts):
            add(m.start(), m.end(), "ACCOUNT", raw,
                registry.pseudonym_for_account(raw))

    # ── Option D: International national IDs ─────────────────────────────
    # These are activated for all documents but are format-specific enough
    # to have very low false-positive rates.

    _INTL_PATTERNS = [
        ("UK_NI", "ACCOUNT"), ("CA_SIN", "SSN"), ("AU_TFN", "SSN"),
        ("BR_CPF", "SSN"), ("BR_CNPJ", "EIN"), ("FR_INSEE", "SSN"),
        ("ES_DNI", "ACCOUNT"), ("MX_RFC", "ACCOUNT"), ("MX_CURP", "ACCOUNT"),
    ]
    for pat_name, ptype in _INTL_PATTERNS:
        for m in PATTERNS[pat_name].finditer(text_rx):
            grp = m.group(1) if m.lastindex else m.group(0)
            # Require at least 6 alphanumeric characters (not just digits)
            if len(re.sub(r'[^A-Za-z0-9]', '', grp)) < 6:
                continue
            if ptype == "SSN":
                add(m.start(), m.end(), "SSN", grp,
                    registry.pseudonym_for_ssn(grp))
            elif ptype == "EIN":
                add(m.start(), m.end(), "EIN", grp,
                    registry.pseudonym_for_ein(grp))
            else:
                add(m.start(), m.end(), "ACCOUNT", grp,
                    registry.pseudonym_for_account(grp))

    # ── Option D: Employment / case / invoice IDs (with label context) ────
    for pat_name in ("EMPLOYEE_ID", "CASE_NUM", "INVOICE_NUM", "LICENSE_PLATE"):
        for m in PATTERNS[pat_name].finditer(text_rx):
            # Use full match (e.g. "EMP-4829103") as original, not just digits
            full = m.group(0).strip()
            grp  = m.group(1) if m.lastindex else full
            add(m.start(), m.end(), "ACCOUNT", full,
                registry.pseudonym_for_account(grp))

    # ── Option D: DOB in prose format ─────────────────────────────────────
    for m in PATTERNS["DOB_PROSE"].finditer(text_rx):
        grp = m.group(1) if m.lastindex else m.group(0)
        add(m.start(), m.end(), "DOB", grp,
            registry.pseudonym_for_dob(grp))

    # ── Option D: DE_ID (11-digit German tax ID) — only with context ──────
    for m in PATTERNS["DE_ID"].finditer(text_rx):
        grp = m.group(1) if m.lastindex else m.group(0)
        prefix = text_rx[max(0, m.start()-50):m.start()].lower()
        if re.search(r'\b(?:steuer|identifikation|tax\s+id|steuernummer)\b', prefix):
            add(m.start(), m.end(), "ACCOUNT", grp,
                registry.pseudonym_for_account(grp))

    # ─────────────────────────────────────────
    #  PASS 2c — OPTION C: CROSS-REFERENCE RESOLUTION
    # ─────────────────────────────────────────
    # After all format-based PII is detected, find role-reference phrases
    # ("the taxpayer", "the patient", "the defendant") that refer to
    # already-identified people, and redact them with the same pseudonym.
    #
    # Only fires when at least one PERSON has been detected and a matching
    # role-reference pattern exists for this document type.

    person_hits = [h for h in hits if h.pii_type == "PERSON"]
    role_pat = get_role_ref_pattern(doc_type)

    if person_hits and role_pat:
        # Use the person whose origin is in the values section as primary.
        # This avoids using a falsely-detected label-section entity.
        primary = None
        for ph in person_hits:
            if values_offset == 0 or ph.start >= values_offset:
                primary = ph
                break
        if primary is None:
            primary = person_hits[0]
        primary_pseudo = primary.pseudonym

        for m in role_pat.finditer(text):
            s, e = m.start(), m.end()
            if overlaps(s, e) or _in_boilerplate(s, e, text):
                continue
            add(s, e, "PERSON", m.group(0), primary_pseudo, "low")

    # ─────────────────────────────────────────
    #  PASS 2b — ADDRESS
    # ─────────────────────────────────────────

    for m in _ADDR_RE.finditer(text):
        raw = m.group(1).strip()
        s, e = m.start(1), m.end(1)
        if overlaps(s, e) or len(raw) < 10:
            continue
        if overlaps_label(s, e):
            continue
        # Suppress false positives: email lines, form boilerplate, multi-line captures
        prefix_ctx = text[max(0, s - 30):s].lower()
        if re.search(r'\b(?:tax|wage|section|pub|form|penalty)\s+$', prefix_ctx):
            continue
        # Suppress if raw contains @ (email matched as address)
        if '@' in raw:
            continue
        # Suppress if raw contains newline (multi-line false positive)
        if '\n' in raw:
            continue
        try:
            parsed, _ = usaddress.tag(raw)
            state = parsed.get("StateName", "")
            if not state:
                for abbr in US_STATE_ABBRS:
                    if re.search(r'\b' + abbr + r'\b', raw):
                        state = abbr
                        break
            if not state:
                for sname, abbr in US_STATE_NAMES.items():
                    if sname in raw.lower():
                        state = abbr
                        break
            has_zip = bool(re.search(r'\b\d{5}(?:-\d{4})?\b', raw))
            if state or has_zip or len(raw) > 30:
                add(s, e, "ADDRESS", raw,
                    registry.pseudonym_for_address(raw, state or "CA"))
        except Exception:
            pass

    # ─────────────────────────────────────────
    #  PASS 3 — PRESIDIO NER (residual)
    # ─────────────────────────────────────────

    ner_text = _find_values_section(text)
    ner_offset = 0
    if ner_text != text:
        first_line = ner_text.split('\n')[0] if ner_text.strip() else ""
        if first_line:
            pos = text.find(first_line)
            if pos != -1:
                ner_offset = pos

    # ALL-CAPS LAST, FIRST
    for m in _LASTFIRST_CAPS.finditer(text):
        last_raw, first_raw = m.group(1), m.group(2)
        if (last_raw.lower() in _FP_WORDS or first_raw.lower() in _FP_WORDS or
                last_raw.lower() in _TITLE_WORDS or first_raw.lower() in _TITLE_WORDS):
            continue
        if _in_boilerplate(m.start(), m.end(), text):
            continue
        if overlaps_label(m.start(), m.end()):
            continue
        f, l = registry.pseudonym_for_name(first_raw.title(), last_raw.title())
        add(m.start(), m.end(), "PERSON", m.group(0), f"{f} {l}")

    # Presidio + xx_ent_wiki_sm
    from engine.models import get_presidio_analyzer, get_nlp_xx
    presidio = get_presidio_analyzer()

    def _flex_pat(name: str) -> re.Pattern:
        """
        Build a pattern that matches the name tokens allowing flexible whitespace
        between them. This handles:
        - Tokens on separate lines: "Tammy\nAllen"
        - Tokens separated by repeated occurrences: "Tammy\nTammy\nTammy\nAllen"
        - Simple space-separated: "Tammy Allen"
        The separator allows any whitespace (including newlines) and also allows
        repetitions of the first word between the two tokens.
        """
        parts = name.strip().split()
        if len(parts) >= 2:
            # For multi-token names, allow flexible whitespace and intermediate
            # repetitions of tokens (PDF stores same name in multiple fields)
            sep = r'(?:\s|' + re.escape(parts[0]) + r'\s*){1,40}'
            pat = (r"(?<![A-Za-z])" +
                   re.escape(parts[0]) + sep +
                   r"[ \t]*".join(re.escape(p) for p in parts[1:]) +
                   r"(?![A-Za-z])")
        else:
            pat = r"(?<![A-Za-z])" + re.escape(parts[0]) + r"(?![A-Za-z])"
        return re.compile(pat, re.IGNORECASE)

    ner_entities: list[tuple[str, str, float]] = []
    normalized = re.sub(r"[ \t]{2,}", " ", ner_text)

    # Presidio — PERSON + ORGANIZATION + other supported types
    if presidio is not None:
        try:
            p_results = presidio.analyze(
                text=normalized,
                language="en",
                entities=["PERSON", "ORGANIZATION", "LOCATION",
                          "EMAIL_ADDRESS", "PHONE_NUMBER",
                          "CREDIT_CARD", "IBAN_CODE",
                          "US_PASSPORT", "US_DRIVER_LICENSE",
                          "US_BANK_NUMBER", "MEDICAL_LICENSE",
                          "IP_ADDRESS", "URL"],
                score_threshold=0.5,
            )
            for r in p_results:
                entity_text = normalized[r.start:r.end]
                # Map Presidio types to our types
                ptype_map = {
                    "PERSON": "PERSON", "ORGANIZATION": "ORG",
                    "LOCATION": "ADDRESS",
                    "EMAIL_ADDRESS": "EMAIL", "PHONE_NUMBER": "PHONE",
                    "CREDIT_CARD": "ACCOUNT", "IBAN_CODE": "ACCOUNT",
                    "US_PASSPORT": "ACCOUNT", "US_DRIVER_LICENSE": "ACCOUNT",
                    "US_BANK_NUMBER": "ACCOUNT", "MEDICAL_LICENSE": "ACCOUNT",
                    "IP_ADDRESS": "ACCOUNT", "URL": "EMAIL",
                }
                label = ptype_map.get(r.entity_type, "PERSON")
                ner_entities.append((entity_text, label, r.score))

                # Handle Presidio-detected format-based PII directly
                if label in ("EMAIL", "PHONE", "ACCOUNT") and r.score >= 0.7:
                    # Find in original text and add directly
                    for fm in re.finditer(re.escape(entity_text), text, re.IGNORECASE):
                        if not overlaps(fm.start(), fm.end()):
                            if label == "EMAIL":
                                pseudo = registry.pseudonym_for_email(entity_text)
                            elif label == "PHONE":
                                pseudo = registry.pseudonym_for_phone(entity_text)
                            else:
                                pseudo = registry.pseudonym_for_account(
                                    re.sub(r'\D', '', entity_text) or entity_text)
                            add(fm.start(), fm.end(), label, entity_text, pseudo, "high")
                            break
        except Exception:
            pass

    # Fallback to raw spaCy if Presidio unavailable
    if not any(e[1] == "PERSON" for e in ner_entities):
        doc_en = get_nlp()(normalized)
        for ent in doc_en.ents:
            if ent.label_ in ("PERSON", "ORG"):
                ner_entities.append((ent.text, ent.label_, 0.75))

    # xx_ent_wiki_sm — non-Latin names
    nlp_xx = get_nlp_xx()
    if nlp_xx is not None:
        doc_xx = nlp_xx(normalized)
        for ent in doc_xx.ents:
            if ent.label_ == "PER":
                ner_entities.append((ent.text, "PERSON", 0.75))
            elif ent.label_ == "ORG":
                ner_entities.append((ent.text, "ORG", 0.65))

    seen_ner: set[str] = set()
    # Process longer entities first — multi-token names (Tammy Allen) should
    # win over single-token entities (Tammy) that would otherwise occupy the span first
    ner_entities_sorted = sorted(ner_entities,
                                  key=lambda e: len(e[0].split()),
                                  reverse=True)
    for ent_text, ent_label, score in ner_entities_sorted:
        if ent_label not in ("PERSON", "ORG"):
            continue

        raw = _clean_person_entity(ent_text)
        norm = " ".join(raw.split())
        if not norm or norm.lower() in _FP_WORDS:
            continue

        tokens = norm.split()
        valid_tokens = [t for t in tokens if _is_valid_name_token(t)]
        if not valid_tokens:
            continue

        if ent_label == "ORG":
            if re.search(r'\d', norm):
                continue
            if re.search(
                r'\b(?:Street|Drive|Avenue|Road|Blvd|Lane|Way|Suite|Park|'
                r'Station|Building|Floor|Wing)\b', norm, re.IGNORECASE
            ):
                continue
            if re.search(
                r'\b(?:wage|tax|statement|form|act|notice|pub(?:lication)?|'
                r'schedule|section|code|regulation|revenue|service|'
                r'department|treasury|irs|medicare|security)\b',
                norm, re.IGNORECASE
            ):
                continue

        name_clean = " ".join(valid_tokens)
        if name_clean in seen_ner or len(name_clean) < 3:
            continue
        if re.match(r'^\d', name_clean):
            continue
        if re.search(r'[a-z]-[A-Z]', name_clean):
            continue
        if re.search(
            r'\b(?:Road|Street|Drive|Avenue|Boulevard|Lane|Court|Place|'
            r'Way|Trail|Circle|Parkway|Highway|Terrace|'
            r'Rd|St|Ave|Blvd|Dr|Ln|Ct|Pl|Trl|Cir|Pkwy|Hwy|Terr)\.?\s*$',
            name_clean, re.IGNORECASE
        ):
            continue
        # Reject if starts with a digit (street numbers like "3213 Clarendon")
        if re.match(r'^\d', name_clean):
            continue
        if re.search(r'\b\d{1,2}\s+(?:AM|PM)\b', name_clean, re.IGNORECASE):
            continue
        if len(valid_tokens) == 1 and ent_label == "PERSON":
            t = valid_tokens[0].title()
            # Check against Census+global name registry (220k surnames, 20k first names)
            if not is_name(t):
                # Also check registry for names we've already seen in this doc
                if t not in registry.firstnames and t not in registry.lastnames:
                    continue
        if ent_label == "ORG" and len(valid_tokens) <= 2:
            if any(t.lower() in {"no","nos","num","ref","see","per",
                                  "via","inc","llc","corp","ltd"}
                   for t in valid_tokens):
                continue
        seen_ner.add(name_clean)

        if len(valid_tokens) >= 2:
            f, l = registry.pseudonym_for_name(valid_tokens[0],
                                                " ".join(valid_tokens[1:]))
            pseudo = f"{f} {l}"
        else:
            pseudo = registry.pseudonym_for_single_name(valid_tokens[0])

        for m in _flex_pat(name_clean).finditer(text, ner_offset):
            if not _in_boilerplate(m.start(), m.end(), text):
                if overlaps_label(m.start(), m.end()):
                    continue
                # Use the clean name (not the raw match with repetitions) as original
                raw_match = m.group(0).strip()
                clean_original = name_clean if len(raw_match) > len(name_clean) * 2 else raw_match
                add(m.start(), m.end(), "PERSON",
                    clean_original, pseudo, "high")
                break

        if len(valid_tokens) >= 2:
            registry.firstnames.setdefault(valid_tokens[0].title(), f)
            registry.lastnames.setdefault(
                " ".join(valid_tokens[1:]).title(), l)

    # ─────────────────────────────────────────
    #  FINALISE
    # ─────────────────────────────────────────

    hits.sort(key=lambda h: h.start)

    seen_keys: set[tuple[str, str]] = set()
    deduped: list[PIIHit] = []
    for h in hits:
        key = (h.pii_type, h.original.strip().lower())
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(h)

    return deduped


# ─────────────────────────────────────────────
#  TEXT REPLACEMENT (OCR path)
# ─────────────────────────────────────────────

def apply_replacements(text: str, hits: list[PIIHit]) -> str:
    result, prev = [], 0
    for h in sorted(hits, key=lambda x: x.start):
        if h.skipped:
            result.append(text[prev:h.end])
        else:
            result.append(text[prev:h.start])
            result.append(h.pseudonym)
        prev = h.end
    result.append(text[prev:])
    return "".join(result)


# ── helper used by IP pattern ──────────────────────────────────────────────
import random as _random
def fake_int(a, b): return _random.randint(a, b)
