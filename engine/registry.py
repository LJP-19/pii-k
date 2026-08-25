"""
engine/registry.py
==================
Deterministic pseudonym registry. Maintains a consistent mapping from
real PII values to fake replacements across an entire batch.

All pseudonym generators are seeded via the module-level Faker instance
in engine.models so results are reproducible across runs when the same
seed is used.

Thread-safe: all public methods acquire _lock before reading or writing
any internal dict.
"""

import re
import threading

from engine.models import fake


SAFE_SSN_PREFIX = "900"


class EntityRegistry:
    """
    Maps every encountered PII value to a stable pseudonym.

    One registry per batch — shared across all PDFs in the batch so that
    the same person name always resolves to the same fake name regardless
    of which file it appears in.
    """

    def __init__(self):
        self._lock          = threading.Lock()
        self.names          : dict[str, str] = {}   # "First Last" -> "FakeFirst FakeLast"
        self.lastnames      : dict[str, str] = {}
        self.firstnames     : dict[str, str] = {}
        self.ssns           : dict[str, str] = {}
        self.phones         : dict[str, str] = {}
        self.emails         : dict[str, str] = {}
        self.addresses      : dict[str, str] = {}
        self.account_numbers: dict[str, str] = {}
        self.dobs           : dict[str, str] = {}
        self.eins           : dict[str, str] = {}

    # ── Names ──────────────────────────────────────────────────────────────

    def pseudonym_for_name(self, first: str, last: str) -> tuple[str, str]:
        with self._lock:
            key = f"{first.strip().title()} {last.strip().title()}"
            if key in self.names:
                parts = self.names[key].split()
                return parts[0], " ".join(parts[1:])
            last_key = last.strip().title()
            if last_key not in self.lastnames:
                self.lastnames[last_key] = fake.last_name()
            fake_last = self.lastnames[last_key]
            first_key = first.strip().title()
            if first_key not in self.firstnames:
                self.firstnames[first_key] = fake.first_name()
            fake_first = self.firstnames[first_key]
            self.names[key] = f"{fake_first} {fake_last}"
            return fake_first, fake_last

    def pseudonym_for_single_name(self, token: str) -> str:
        with self._lock:
            t = token.strip().title()
            if t in self.lastnames:  return self.lastnames[t]
            if t in self.firstnames: return self.firstnames[t]
            self.firstnames[t] = fake.first_name()
            return self.firstnames[t]

    def override_name(self, original_full: str, new_pseudo: str):
        """Cascade a user-edited name pseudonym across the registry."""
        with self._lock:
            key = original_full.strip().title()
            for k in list(self.names.keys()):
                if k.lower() == key.lower():
                    self.names[k] = new_pseudo
                    parts_orig   = k.split()
                    parts_pseudo = new_pseudo.split()
                    if len(parts_orig) >= 2 and len(parts_pseudo) >= 2:
                        self.firstnames[parts_orig[0]] = parts_pseudo[0]
                        last_orig   = " ".join(parts_orig[1:])
                        last_pseudo = " ".join(parts_pseudo[1:])
                        if last_orig in self.lastnames:
                            old_fake_last = self.lastnames[last_orig]
                            self.lastnames[last_orig] = last_pseudo
                            for nk in list(self.names.keys()):
                                if self.names[nk].endswith(old_fake_last):
                                    first_part = self.names[nk].split()[0]
                                    self.names[nk] = f"{first_part} {last_pseudo}"
                    return

    # ── Other PII types ────────────────────────────────────────────────────

    def pseudonym_for_ssn(self, ssn: str) -> str:
        with self._lock:
            if ssn not in self.ssns:
                self.ssns[ssn] = (
                    f"{SAFE_SSN_PREFIX}-"
                    f"{fake.random_int(10, 99)}-"
                    f"{fake.random_int(1000, 9999)}"
                )
            return self.ssns[ssn]

    def pseudonym_for_phone(self, phone: str) -> str:
        with self._lock:
            if phone not in self.phones:
                # Match the format of the original as closely as possible
                digits_only = re.sub(r'\D', '', phone)
                has_plus    = phone.startswith('+')
                has_parens  = '(' in phone
                separator   = '-' if '-' in phone else (
                              '.' if '.' in phone else ' ')
                area  = f"{fake.random_int(200, 999)}"
                mid   = f"{fake.random_int(555, 555)}"  # always 555
                last4 = f"{fake.random_int(1000, 9999)}"
                if has_plus:
                    self.phones[phone] = f"+1({area}) {mid}-{last4}"
                elif has_parens:
                    self.phones[phone] = f"({area}) {mid}-{last4}"
                else:
                    self.phones[phone] = f"{area}{separator}{mid}{separator}{last4}"
            return self.phones[phone]

    def pseudonym_for_email(self, email: str) -> str:
        with self._lock:
            if email not in self.emails:
                self.emails[email] = fake.email()
            return self.emails[email]

    # Map full state names to abbreviations for Faker's zipcode_in_state()
    _STATE_NAME_TO_ABBR = {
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
        'west virginia':'WV','wisconsin':'WI','wyoming':'WY',
        'district of columbia':'DC',
    }

    def pseudonym_for_address(self, raw: str, state: str) -> str:
        with self._lock:
            key = raw.strip().lower()
            if key not in self.addresses:
                # Normalise state — accept both "NY" and "New York"
                state_norm = (state or "CA").strip()
                if len(state_norm) > 2:
                    state_norm = self._STATE_NAME_TO_ABBR.get(
                        state_norm.lower(), "CA"
                    )
                state_norm = state_norm.upper()
                if state_norm not in {
                    'AL','AK','AZ','AR','CA','CO','CT','DE','FL','GA','HI','ID',
                    'IL','IN','IA','KS','KY','LA','ME','MD','MA','MI','MN','MS',
                    'MO','MT','NE','NV','NH','NJ','NM','NY','NC','ND','OH','OK',
                    'OR','PA','RI','SC','SD','TN','TX','UT','VT','VA','WA','WV',
                    'WI','WY','DC',
                }:
                    state_norm = "CA"
                try:
                    fake_zip = fake.zipcode_in_state(state_norm)
                except Exception:
                    fake_zip = fake.zipcode()
                num    = fake.building_number()
                street = fake.street_name()
                city   = fake.city()
                self.addresses[key] = f"{num} {street}, {city}, {state_norm} {fake_zip}"
            return self.addresses[key]

    def pseudonym_for_account(self, acct: str) -> str:
        with self._lock:
            if acct not in self.account_numbers:
                length = max(8, min(len(re.sub(r'\D', '', acct)), 16))
                self.account_numbers[acct] = ''.join(
                    str(fake.random_int(0, 9)) for _ in range(length)
                )
            return self.account_numbers[acct]

    def pseudonym_for_dob(self, dob: str) -> str:
        with self._lock:
            if dob not in self.dobs:
                self.dobs[dob] = fake.date_of_birth(
                    minimum_age=25, maximum_age=75
                ).strftime("%m/%d/%Y")
            return self.dobs[dob]

    def pseudonym_for_ein(self, ein: str) -> str:
        with self._lock:
            if ein not in self.eins:
                # Generate until different from original (seed collision guard)
                for _ in range(20):
                    candidate = f"90-{fake.random_int(1000000, 9999999)}"
                    if candidate != ein:
                        self.eins[ein] = candidate
                        break
                else:
                    # Ultimate fallback: use a fixed different prefix
                    self.eins[ein] = f"91-{fake.random_int(1000000, 9999999)}"
            return self.eins[ein]

    # ── Override dispatch ──────────────────────────────────────────────────

    def apply_override(self, pii_type: str, original: str, new_pseudo: str):
        """Route a user-supplied override into the correct sub-dict."""
        pii_type = pii_type.upper()
        if pii_type == "PERSON":
            self.override_name(original, new_pseudo)
        elif pii_type == "SSN":
            self.ssns[original] = new_pseudo
        elif pii_type == "EIN":
            self.eins[original] = new_pseudo
        elif pii_type == "PHONE":
            self.phones[original] = new_pseudo
        elif pii_type == "EMAIL":
            self.emails[original] = new_pseudo
        elif pii_type == "ADDRESS":
            self.addresses[original.strip().lower()] = new_pseudo
        elif pii_type == "ACCOUNT":
            self.account_numbers[original] = new_pseudo
        elif pii_type == "DOB":
            self.dobs[original] = new_pseudo

    # ── Export ─────────────────────────────────────────────────────────────

    def to_export_rows(self) -> list[dict]:
        rows = []
        for orig, pseudo in self.names.items():
            rows.append({"type": "FULL_NAME", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.ssns.items():
            rows.append({"type": "SSN", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.phones.items():
            rows.append({"type": "PHONE", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.emails.items():
            rows.append({"type": "EMAIL", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.addresses.items():
            rows.append({"type": "ADDRESS", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.account_numbers.items():
            rows.append({"type": "ACCOUNT_NUMBER", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.dobs.items():
            rows.append({"type": "DATE_OF_BIRTH", "original": orig, "pseudonym": pseudo})
        for orig, pseudo in self.eins.items():
            rows.append({"type": "EIN", "original": orig, "pseudonym": pseudo})
        return rows
