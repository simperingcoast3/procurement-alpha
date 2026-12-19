"""Company-name normalisation used for both procurement suppliers and listed issuers."""
import re
import unicodedata

# Legal-form words removed from the END of a name (applied repeatedly).
_LEGAL_SUFFIXES = [
    "public limited company", "limited liability partnership", "limited liability company",
    "limited", "ltd", "plc", "llp", "llc", "lp", "inc", "incorporated", "corp", "corporation",
    "co", "company", "gmbh", "ag", "sa", "se", "nv", "bv", "ab", "asa", "oyj", "spa", "srl", "pty", "cic",
]
_SUFFIX_RE = re.compile(r"(?:\s+(?:" + "|".join(re.escape(s) for s in _LEGAL_SUFFIXES) + r"))+$")
_PAREN_UK = re.compile(r"\((?:uk|gb|england|scotland)\)")


def normalise(name: str | None) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"(?<=\b[a-z])\.", "", s)     # p.l.c. -> plc, u.k. -> uk
    s = _PAREN_UK.sub(" uk ", s)
    s = re.sub(r"\(\s*\d+(?:\s*(?:,|and|&)\s*\d+)*\s*\)", " ", s)   # lot annotations: "(1, 2, 3)"
    s = s.replace("&", " and ").replace("+", " and ")
    s = re.sub(r"\bt/a\b.*$", "", s)          # "X Ltd t/a Y" -> keep legal entity
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^the ", "", s)
    prev = None
    while prev != s:
        prev = s
        s = _SUFFIX_RE.sub("", s).strip()
    return s


# Words that are too generic to identify a company on their own.
GENERIC_TOKENS = {
    "group", "holdings", "holding", "international", "global", "services", "service", "solutions",
    "systems", "technology", "technologies", "uk", "the", "and", "of", "capital", "partners",
    "management", "consulting", "investments", "trust", "fund", "energy", "resources", "industries",
    "enterprises", "associates", "digital", "data", "network", "networks", "media", "care", "health",
    "healthcare", "property", "properties", "plc", "first", "one", "new", "smart", "green", "national",
    "british", "london", "europe", "european", "software", "security", "support", "facilities",
}


# Words describing corporate structure only. Removed from the end of an issuer name to get the
# name its subsidiaries usually share ("babcock international group" -> "babcock").
STRUCTURAL_TOKENS = {"group", "holdings", "holding", "international", "global", "worldwide", "uk", "and", "the", "plc"}


def distinctive_core(norm: str) -> str:
    toks = norm.split()
    while len(toks) > 1 and toks[-1] in STRUCTURAL_TOKENS:
        toks.pop()
    return " ".join(toks)


def is_common_word(core: str, threshold: float = 3.3) -> bool:
    """True when a one-word core is an ordinary English word or common name (e.g. 'future', 'berkeley'),
    so a shared prefix is weak evidence. Uses word-frequency data when available."""
    if " " in core:
        return False
    try:
        from wordfreq import zipf_frequency
    except ImportError:  # be conservative without the word list
        return True
    return zipf_frequency(core, "en") >= threshold


def is_distinctive(core: str) -> bool:
    toks = core.split()
    if not toks:
        return False
    if all(t in GENERIC_TOKENS for t in toks):
        return False
    return len(core.replace(" ", "")) >= 4


def normalise_ch_number(raw: str | None) -> str | None:
    """Companies House numbers are 8 chars; numeric ones are zero-padded (e.g. 2061898 -> 02061898)."""
    if not raw:
        return None
    s = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    if not s:
        return None
    if s.isdigit():
        return s.zfill(8) if len(s) <= 8 else None
    m = re.fullmatch(r"([A-Z]{2})(\d{1,6})", s)
    if m:
        return m.group(1) + m.group(2).zfill(6)
    return s if len(s) == 8 else None
