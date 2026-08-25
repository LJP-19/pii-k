"""
engine/models.py
================
Singleton holders for heavyweight models loaded once at startup.

Two NER models are used in tandem:
  en_core_web_lg  — primary English model, high accuracy on English names
  xx_ent_wiki_sm  — secondary multilingual model, catches non-English names
                    (Asian, Hispanic, Arabic, Eastern European, etc.)

Results from both models are unioned in detector.py so coverage is
the maximum of what either model can find.
"""

from faker import Faker

fake = Faker("en_US")
Faker.seed(0)

_nlp_en = None   # en_core_web_lg
_nlp_xx = None   # xx_ent_wiki_sm (multilingual)
_presidio = None # Presidio AnalyzerEngine


def load_spacy(model: str = "en_core_web_lg") -> None:
    """Load both NER models. model arg is kept for API compatibility."""
    global _nlp_en, _nlp_xx

    import sys
    from pathlib import Path
    import spacy

    def _load_one(name: str):
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).parent
            candidates = [
                exe_dir / name,
                exe_dir / "_internal" / name,
                Path(getattr(sys, "_MEIPASS", "")) / name,
            ]
            for path in candidates:
                if path.is_dir() and (path / "config.cfg").is_file():
                    return spacy.load(path)
            return None
        try:
            return spacy.load(name)
        except OSError:
            return None

    if _nlp_en is None:
        print(f"Loading spaCy model 'en_core_web_lg'…", flush=True)
        _nlp_en = _load_one("en_core_web_lg")
        if _nlp_en is None:
            raise OSError("Could not load en_core_web_lg. Run: pip install <model wheel>")
        print("spaCy model ready.", flush=True)

    if _nlp_xx is None:
        _nlp_xx = _load_one("xx_ent_wiki_sm")
        if _nlp_xx:
            print("Multilingual model (xx_ent_wiki_sm) loaded.", flush=True)
        else:
            print("Note: xx_ent_wiki_sm not found — English-only NER active.", flush=True)


def get_nlp():
    """Return the primary English NER pipeline."""
    global _nlp_en
    if _nlp_en is None:
        load_spacy()
    return _nlp_en


def get_nlp_xx():
    """Return the multilingual NER pipeline, or None if not installed."""
    global _nlp_xx
    if _nlp_en is None:
        load_spacy()
    return _nlp_xx


def get_presidio_analyzer():
    """
    Return a cached Presidio AnalyzerEngine backed by our spaCy model.
    Returns None if Presidio is not installed (non-fatal — falls back to spaCy).
    """
    global _presidio
    if _presidio is not None:
        return _presidio

    if _nlp_en is None:
        load_spacy()

    try:
        from presidio_analyzer import AnalyzerEngine
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        config = {
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
        }
        provider = NlpEngineProvider(nlp_configuration=config)
        nlp_engine = provider.create_engine()
        _presidio = AnalyzerEngine(
            nlp_engine=nlp_engine,
            supported_languages=["en"],
        )
        print("Presidio analyzer ready.", flush=True)
    except Exception as e:
        print(f"Note: Presidio unavailable ({e}) — using spaCy NER directly.",
              flush=True)
        _presidio = None

    return _presidio
