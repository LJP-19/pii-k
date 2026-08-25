"""
build/hooks/hook-spacy.py
=========================
Custom PyInstaller hook for spaCy.

spaCy uses a plugin registry (catalogue) and loads pipeline components
dynamically via entry points.  Without this hook, PyInstaller misses the
Cython extension modules and factory registrations.
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules

# Collect everything spaCy brings along
datas, binaries, hiddenimports = collect_all("spacy")

# Explicitly add all language data modules (en is what we need;
# adding a few extras costs little and prevents edge cases)
hiddenimports += collect_submodules("spacy.lang")
hiddenimports += collect_submodules("spacy.pipeline")
hiddenimports += collect_submodules("spacy.tokens")
hiddenimports += collect_submodules("spacy.morphology")
hiddenimports += collect_submodules("spacy.syntax")
hiddenimports += collect_submodules("spacy.ml")
hiddenimports += collect_submodules("spacy.training")
hiddenimports += [
    "spacy.lang.en",
    "spacy.lang.en.stop_words",
    "spacy.lang.en.lex_attrs",
    "spacy.lang.en.punctuation",
    "spacy.lang.en.syntax_iterators",
    "spacy.lang.en.tag_map",
    "spacy.lang.en.morph_rules",
    "spacy.pipeline.ner",
    "spacy.pipeline.tok2vec",
    "spacy.pipeline.tagger",
    "spacy.pipeline.senter",
]
