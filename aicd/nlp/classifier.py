"""Natural-language complaint understanding (fully local, no model required).

Pipeline: normalise -> expand contractions -> canonicalise synonyms -> correct typos
-> light stemming -> match symptom phrases from the knowledge base -> rank symptoms
and Windows subsystems (categories).
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache

from ..config import resource_path

STOPWORDS = {
    "the", "a", "an", "my", "is", "are", "am", "was", "were", "it", "its", "i", "to", "of", "and", "on", "in",
    "at", "for", "this", "that", "very", "really", "so", "just", "be", "been", "has", "have", "had", "with",
    "please", "help", "fix", "suddenly", "anymore", "any", "some",
    "when", "while", "since", "after", "now", "today", "also", "all", "there", "but", "or", "from", "do", "does",
    "did", "got", "get", "getting", "keep", "keeps", "always", "again", "too", "much", "what", "why", "how",
    "we", "you", "your", "our", "can", "could", "would", "should", "will", "im", "ive", "dont",
    # ordinary words that spelling correction would turn into "crashing" or "hangs"
    "causing", "causes", "hands", "handsfree", "handed",
}
NEGATIONS = {"not", "no", "never", "cannot", "unable"}

CONTRACTIONS = [
    (r"\b(cant|cannt|cnt)\b", "can not"), (r"\bwont\b", "will not"),
    (r"\b(dont|doesnt|didnt|isnt|wasnt|arent|werent|couldnt|wouldnt|shouldnt|havent|hasnt|aint)\b", "not"),
    (r"won['’]?t", "will not"), (r"can['’]t", "can not"), (r"cannot", "can not"), (r"n['’]t\b", " not"),
    (r"['’]re\b", " are"), (r"['’]m\b", " am"), (r"['’]s\b", ""), (r"['’]ve\b", " have"), (r"['’]ll\b", " will"),
    (r"['’]d\b", " would"),
]


def stem(tok: str) -> str:
    if len(tok) <= 4 or tok[0].isdigit():
        return tok
    for suf in ("ing", "ed", "es", "s"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            return tok[: -len(suf)]
    return tok


@dataclass
class Classification:
    text: str
    tokens: list[str]
    symptoms: list[tuple[str, float]] = field(default_factory=list)      # (symptom id, score)
    categories: list[tuple[str, float]] = field(default_factory=list)    # (category, relative 0..1)
    confidence: float = 0.0       # 0..1, how clearly the complaint maps to known symptoms
    matched_phrases: dict[str, list[str]] = field(default_factory=dict)
    error_codes: list[str] = field(default_factory=list)

    @property
    def unclear(self) -> bool:
        return self.confidence < 0.34

    def symptom_ids(self) -> list[str]:
        return [s for s, _ in self.symptoms]


@lru_cache(maxsize=1)
def load_kb() -> dict:
    with open(resource_path("nlp", "knowledge_base.json"), encoding="utf-8") as fh:
        return json.load(fh)


class SymptomClassifier:
    def __init__(self, kb: dict | None = None):
        self.kb = kb or load_kb()
        self.categories = self.kb["categories"]
        # synonym variant (normalised) -> canonical word
        self.multi_syn: list[tuple[str, str]] = []
        self.single_syn: dict[str, str] = {}
        for canon, variants in self.kb["synonyms"].items():
            for v in variants:
                v_norm = self._basic(v)
                if " " in v_norm:
                    self.multi_syn.append((v_norm, canon))
                elif v_norm and v_norm != canon:
                    self.single_syn.setdefault(v_norm, canon)
        self.multi_syn.sort(key=lambda p: -len(p[0]))
        self.symptoms = []
        vocab: set[str] = set(self.kb["synonyms"].keys()) | set(self.single_syn.keys())
        for sym in self.kb["symptoms"]:
            phrases = []
            for ph in sym["phrases"]:
                toks = self._tokens(ph, fix_typos=False)
                if toks:
                    phrases.append((ph, frozenset(toks)))
                    vocab.update(self._raw_tokens(ph))
            self.symptoms.append({**sym, "compiled": phrases})
        self.vocab = sorted(v for v in vocab if len(v) >= 3)
        self.related = self.kb.get("related_categories", {})

    # -- text processing --------------------------------------------------
    @staticmethod
    def _basic(text: str) -> str:
        t = text.lower().replace("’", "'")
        for pat, rep in CONTRACTIONS:
            t = re.sub(pat, rep, t)
        t = t.replace("_", " ")
        # "full check up", "complete scan": a request for a general check, not a full disk
        t = re.sub(r"\b(full|complete|whole|general|total)\s+(system\s+|pc\s+|computer\s+)?"
                   r"(check[\s-]?up|check|scan|test|diagnosis|diagnostic)s?\b", "checkup", t)
        t = re.sub(r"wi[\s-]?fi", "wifi", t)
        # common sound-alike mistakes: "cant here" -> "cannot hear", "know sound" -> "no sound"
        t = re.sub(r"\b(can ?not|cant|could not|not able to) here\b", "cannot hear", t)
        t = re.sub(r"\bknow (sound|internet|display|picture|signal)\b", r"no \1", t)
        t = re.sub(r"[^a-z0-9.%_ ]+", " ", t)
        t = re.sub(r"(?<![0-9])\.|\.(?![0-9a-z])", " ", t)
        return re.sub(r"\s+", " ", t).strip()

    def _raw_tokens(self, text: str) -> list[str]:
        t = " " + self._basic(text) + " "
        for variant, canon in self.multi_syn:
            t = t.replace(" " + variant + " ", " " + canon + " ")
            if " " + variant + "s " in t or " " + variant + "es " in t:     # plural: "blue screens"
                t = t.replace(" " + variant + "s ", " " + canon + " ").replace(" " + variant + "es ", " " + canon + " ")
        return [self.single_syn.get(w, self.single_syn.get(w[:-1], w) if w.endswith("s") and len(w) > 4 else w)
                for w in t.split()]

    def _tokens(self, text: str, fix_typos: bool = True) -> list[str]:
        out = []
        for w in self._raw_tokens(text):
            if fix_typos and len(w) >= 4 and w != "checkup" and not w[0].isdigit() and w not in STOPWORDS and w not in self.single_syn \
                    and w not in getattr(self, "vocab", []) and not self._known_root(w):
                close = difflib.get_close_matches(w, self.vocab, n=1, cutoff=0.82)
                if not close and len(w) >= 5:
                    # looser match for longer words, but only with the same first letter ("brightnes", "conecting")
                    close = [c for c in difflib.get_close_matches(w, self.vocab, n=3, cutoff=0.74) if c[0] == w[0]][:1]
                if close:
                    w = self.single_syn.get(close[0], close[0])
            if w in STOPWORDS:
                continue
            if w in NEGATIONS:
                w = "not"
            out.append(stem(w))
        return out

    def _known_root(self, w: str) -> bool:
        """True when the word is a normal form of a known word ("starting" -> "start"); never 'correct' those."""
        roots = getattr(self, "_roots", None)
        if roots is None:
            roots = self._roots = {stem(v) for v in getattr(self, "vocab", [])}
        return stem(w) in roots

    # -- classification ---------------------------------------------------
    def classify(self, text: str) -> Classification:
        tokens = self._tokens(text)
        tokset = set(tokens)
        result = Classification(text=text, tokens=tokens)
        result.error_codes = sorted(set(re.findall(r"0x[0-9a-fA-F]{6,8}", text.lower())))
        sym_scores: dict[str, float] = {}
        for sym in self.symptoms:
            matched = [(ph, len(toks)) for ph, toks in sym["compiled"] if toks <= tokset]
            if not matched:
                continue
            matched.sort(key=lambda m: -m[1])
            best = matched[0][1]
            score = sym.get("weight", 2) * (best + 0.25 * (len(matched) - 1))
            sym_scores[sym["id"]] = score
            result.matched_phrases[sym["id"]] = [m[0] for m in matched[:4]]
        if result.error_codes:
            for code in result.error_codes:
                if code in self.kb.get("update_error_codes", {}):
                    sym_scores["update_failed"] = sym_scores.get("update_failed", 0) + 6
                elif code in self.kb.get("bugchecks", {}):
                    sym_scores["bsod"] = sym_scores.get("bsod", 0) + 6
        self._demote_context(text, sym_scores, result.matched_phrases)
        ranked = sorted(sym_scores.items(), key=lambda kv: -kv[1])
        result.symptoms = ranked
        by_id = {s["id"]: s for s in self.symptoms}
        cat_scores: dict[str, float] = {}
        for sid, sc in ranked:
            cat = by_id[sid]["category"]
            cat_scores[cat] = cat_scores.get(cat, 0) + sc
            for rel in self.related.get(sid, []):
                cat_scores[rel] = cat_scores.get(rel, 0) + 0.3 * sc
        if cat_scores:
            top = max(cat_scores.values())
            result.categories = sorted(((c, round(s / top, 3)) for c, s in cat_scores.items()), key=lambda kv: -kv[1])
            top_sym = ranked[0][1]
            result.confidence = round(min(1.0, top_sym / 9.0), 3)
        return result

    @staticmethod
    def _demote_context(text: str, scores: dict[str, float], matched: dict[str, list[str]]):
        """Words that only say *when* it began must not outrank *what* is broken ("no sound after the update",
        "the printer stopped working")."""
        others = [s for s in scores if s not in ("update_failed", "undo_recent_change")]
        if others and re.search(r"\b(after|since|following)\b.{0,40}\b(update|upgrad)", text.lower()):
            for sid, factor in (("update_failed", 0.3), ("undo_recent_change", 0.6)):
                if sid in scores:
                    scores[sid] *= factor
        if set(matched.get("app_crash", [])) <= {"stopped working", "has stopped"} and len(scores) > 1 and "app_crash" in scores:
            scores["app_crash"] *= 0.5

    def category_label(self, cat: str) -> str:
        return self.categories.get(cat, cat.title())
