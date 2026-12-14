"""French-only quality layer: prompt rules, glossary, and a deterministic text scanner.

Three jobs live here so the rest of the pipeline stays small:

1. **Prompt blocks written in French** (`system_block`, `step_directive`) with the
   one rule ``FRENCH_RULE``, a banned-word list with French replacements, and the
   brand glossary (« formule Découverte / Énergie / Gagnant »).
2. **Glossary parsing** from the optional workspace file ``french_glossary.md``
   (falls back to the defaults below when the file does not exist).
3. **A scanner** (`scan_french`) that finds English words, banned words, brand-term
   variants, placeholders and French spelling errors. Hard gates, the brief/outline/
   meta checks and the pre-publish check all use it.

Nothing here inserts default text. Banned English words are replaced from the
glossary in code; remaining issues get at most one targeted snippet repair.
"""

from __future__ import annotations

import html as _html
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

FRENCH_RULE = (
    "Tout en français, aucun mot anglais, y compris titres, FAQ, tableaux et méta."
)

GLOSSARY_FILENAME = "french_glossary.md"
GLOSSARY_LABEL = "Glossaire français (termes de marque, mots interdits)"

# ---------------------------------------------------------------------------
# Defaults (overridable per workspace through french_glossary.md)
# ---------------------------------------------------------------------------

# English word or phrase  ->  French replacement.
DEFAULT_BANNED: dict[str, str] = {
    "hero": "image principale",
    "bullet": "puce",
    "from": "issu de",
    "bowl": "bol",
    "wrap": "galette roulée",
    "snack": "collation",
    "pack": "formule",
    "coaching": "accompagnement",
    "coach": "accompagnateur",
    "batch cooking": "préparation des repas à l'avance",
    "meal prep": "préparation des repas",
    "meal": "repas",
    "lunch": "déjeuner",
    "lunchbox": "boîte-repas",
    "dinner": "dîner",
    "breakfast": "petit-déjeuner",
    "brunch": "repas tardif du matin",
    "takeaway": "plat à emporter",
    "topping": "garniture",
    "dressing": "vinaigrette",
    "healthy": "sain",
    "fresh": "frais",
    "fitness": "remise en forme",
    "workout": "séance d'entraînement",
    "tips": "conseils",
    "tip": "conseil",
    "recipe": "recette",
    "delivery": "livraison",
    "subscription": "abonnement",
    "box": "boîte",
    "vegan": "végétalien",
    "gluten free": "sans gluten",
    "low carb": "pauvre en glucides",
    "high protein": "riche en protéines",
    "protein": "protéine",
    "lifestyle": "mode de vie",
    "feedback": "retour",
    "deadline": "échéance",
    "meeting": "réunion",
    "mindset": "état d'esprit",
    "boost": "coup de pouce",
    "cluster": "regroupement thématique",
    "tag": "étiquette",
    "swap": "remplacement",
    "hook": "accroche",
    "snippet": "extrait",
    "workflow": "processus",
    "insight": "enseignement",
    "landing page": "page d'atterrissage",
    "key takeaways": "à retenir",
    "table of contents": "sommaire",
    "table of content": "sommaire",
    # Headings and labels that come from English templates.
    "frequently asked questions": "questions fréquentes",
    "related articles": "articles associés",
    "related posts": "articles associés",
    "read more": "lire la suite",
    "learn more": "en savoir plus",
    "next steps": "prochaines étapes",
    "final thoughts": "pour conclure",
    "our story": "notre histoire",
    "about us": "à propos de nous",
    "contact us": "contactez-nous",
    "how it works": "comment ça marche",
    "why choose us": "pourquoi nous choisir",
    "pro tips": "conseils d'expert",
    "see also": "voir aussi",
    "get started": "commencer",
    "sign up": "s'inscrire",
}

# Brand terms the model must use exactly as written (and never rename).
DEFAULT_BRAND_TERMS: tuple[str, ...] = (
    "formule Découverte",
    "formule Énergie",
    "formule Gagnant",
)

# Words a model likes to swap in for « formule » when it forgets the glossary.
_BRAND_ALT_NOUNS = (
    "pack",
    "offre",
    "forfait",
    "menu",
    "box",
    "kit",
    "programme",
    "pass",
    "abonnement",
    "plan",
)

# Foreign words that are accepted as-is in French copy (food and culture terms the
# dictionaries often miss). Extend per workspace in french_glossary.md.
DEFAULT_ALLOWED: frozenset[str] = frozenset(
    {
        "quinoa", "tofu", "houmous", "hummus", "wasabi", "sushi", "pizza", "curry",
        "kiwi", "pesto", "falafel", "kebab", "tahini", "tempeh", "seitan", "miso",
        "matcha", "granola", "muesli", "ketchup", "yaourt", "boulgour", "brocoli",
        "brocolis", "edamame", "guacamole", "tzatziki", "taboulé", "tajine",
        "seo", "faq", "url", "html", "pdf", "web", "email", "e-mail", "wifi",
        "week-end", "marketing", "blog", "internet", "site", "newsletter",
        "méta", "meta",
    }
)

# ---------------------------------------------------------------------------
# English words that are NOT French words (curated; the dictionaries we use for
# spelling happen to contain many English words, so they cannot be trusted here).
# ---------------------------------------------------------------------------

_ENGLISH_ONLY_WORDS = """
the and with your you yours for from this that these those are was were been being
have has had having will would could should can cannot may might shall what when where
why how which who whom whose their theirs there here they them its his hers himself
herself itself not also just only more most much many some any all each every other
another such than then into onto over under about above below after before between
through during without within because while until again very really too own same both
either neither whether although though however therefore thus yet still already even
ever never always often sometimes maybe perhaps once twice of to at by is it be we
get gets getting make makes making take takes taking use uses using used need needs
want wants find finds learn learns read reads click clicks start starts started
starting try tries trying keep keeps help helps helping give gives know knows think
thinks look looks show shows tell tells ask asks work works working build builds
building choose chooses create creates share subscribe download order orders ordering
best better good great easy quick fast fresh healthy daily weekly monthly today
tomorrow yesterday new free top ultimate complete essential perfect tasty delicious
homemade balanced light full
tips tip recipe recipes meal meals lunch dinner breakfast brunch snack snacks bowl
bowls wrap wraps pack packs coaching coach coaches batch cooking prep topping toppings
dressing takeaway delivery subscription box boxes fitness workout workouts program
programs cluster clusters tag tags swap swaps feedback deadline meeting mindset boost
goal goals team customer customers weight loss diet protein proteins carb carbs fiber
benefits benefit results lifestyle journey website online offline contents takeaways
key low high frequently asked related our story stories next step steps thoughts thought
january february march april june july august september october november december
monday tuesday wednesday thursday friday saturday sunday
""".split()

ENGLISH_ONLY: frozenset[str] = frozenset(_ENGLISH_ONLY_WORDS)

# Dates and labels that show up when a template is not localised.
_ENGLISH_DATE_ABBR = re.compile(
    r"(?<![\w])(?:Jan|Feb|Apr|Aug|Sep|Sept|Dec)\.(?!\w)"
)

# ---------------------------------------------------------------------------
# Placeholders and legacy fallback text that must never be published
# ---------------------------------------------------------------------------

_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "marqueur [INSERT/VERIFY/TODO…]",
        re.compile(
            r"\[\s*(?:insert|verify|todo|tbd|draft\s+note|placeholder|citation\s+needed|"
            r"xxx|à\s+compléter|a\s+completer)\b[^\]]*\]",
            re.I,
        ),
    ),
    (
        "texte de remplacement entre crochets",
        re.compile(
            r"\[\s*(?:not\s+available\s+yet|none|not\s+yet\s+provided|not\s+provided|"
            r"missing|draft\s+missing|outline\s+missing|perplexity[^\]]*|"
            r"…\s*excerpt\s+truncated\s*…)\s*\]",
            re.I,
        ),
    ),
    ("variable {{…}} non remplacée", re.compile(r"\{\{[^}]*\}\}")),
    ("lorem ipsum", re.compile(r"lorem\s+ipsum", re.I)),
    ("TODO / TBD", re.compile(r"(?<![\w-])(?:TODO|TBD|XXX)(?![\w-])")),
    ("points de suspension entre crochets", re.compile(r"\[\s*(?:\.{3}|…)\s*\]")),
    (
        "ancien texte par défaut (FAQ)",
        re.compile(
            r"it depends on (?:the task|your situation)|"
            r"cela dépend de votre situation, de vos contraintes et de ce que vous "
            r"pouvez préparer d['’]abord|"
            r"commencez par une étape claire avec un résultat simple à vérifier|"
            r"ajustez ensuite selon ce résultat avant d['’]élargir|"
            r"start with one clear (?:step|job)|"
            r"review the result before you widen",
            re.I,
        ),
    ),
)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class Glossary:
    banned: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_BANNED))
    brand_terms: list[str] = field(default_factory=lambda: list(DEFAULT_BRAND_TERMS))
    allowed: set[str] = field(default_factory=lambda: set(DEFAULT_ALLOWED))


@dataclass(frozen=True)
class FrenchIssue:
    code: str  # fr_english_word | fr_banned_word | fr_brand_term | fr_placeholder | fr_spelling
    term: str
    suggestion: str = ""
    context: str = ""
    count: int = 1
    severity: str = "error"

    def message(self, lang: str = "fr") -> str:
        where = f' (ex. : « {self.context} »)' if self.context else ""
        n = f" ×{self.count}" if self.count > 1 else ""
        if lang != "fr" and self.code == "fr_placeholder":
            term = "unreplaced {{…}} variable" if self.term == "variable {{…}} non remplacée" else self.term
            where_en = f' (e.g. "{self.context}")' if self.context else ""
            return f"Placeholder or default text: {term}{n}. Write real content.{where_en}"
        if self.code == "fr_english_word":
            tip = f" Remplacez-le par un mot français{': « ' + self.suggestion + ' »' if self.suggestion else ''}."
            return f"Mot anglais « {self.term} »{n}.{tip}{where}"
        if self.code == "fr_english_heading":
            tip = f" Écrivez « {self.suggestion} »." if self.suggestion else (
                " Réécrivez ce titre en français."
            )
            return f"Titre en anglais « {self.term} ».{tip}"
        if self.code == "fr_banned_word":
            return (
                f"Mot interdit « {self.term} »{n} : écrivez « {self.suggestion} ».{where}"
            )
        if self.code == "fr_brand_term":
            return (
                f"Terme de marque incorrect « {self.term} »{n} : utilisez exactement "
                f"« {self.suggestion} ».{where}"
            )
        if self.code == "fr_placeholder":
            return f"Texte provisoire ou par défaut : {self.term}{n}. Réécrivez un vrai contenu.{where}"
        if self.code == "fr_spelling":
            tip = f" Correction probable : « {self.suggestion} »." if self.suggestion else ""
            return f"Faute d'orthographe « {self.term} »{n}.{tip}{where}"
        return f"{self.term}{n}{where}"


class FrenchQualityError(RuntimeError):
    """Raised when French checks still fail after every retry."""

    def __init__(self, label: str, issues: list[FrenchIssue], text: str = ""):
        self.text = text
        self.label = label
        self.issues = issues
        super().__init__(format_issues(issues, header=f"{label} : contrôle de français échoué"))


def format_issues(issues: list[FrenchIssue], *, header: str = "", limit: int = 40) -> str:
    lines = [header] if header else []
    for issue in issues[:limit]:
        lines.append(f"- {issue.message()}")
    if len(issues) > limit:
        lines.append(f"- … et {len(issues) - limit} autre(s) problème(s).")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Glossary file
# ---------------------------------------------------------------------------

_ARROW = re.compile(r"\s*(?:→|->|=>|=|:)\s*")


def _clean_term(raw: str) -> str:
    return raw.strip().strip("«»\"“”'`").strip()


def parse_glossary(text: str | None) -> Glossary:
    """Merge ``french_glossary.md`` into the defaults.

    Recognised sections (heading words are enough, any ``#`` level)::

        ## Termes de la marque        -> "- formule Découverte"
        ## Mots interdits             -> "- bowl → bol"
        ## Mots autorisés             -> "- NomPropre"
    """
    glossary = Glossary()
    if not (text or "").strip():
        return glossary

    brand: list[str] = []
    banned: dict[str, str] = {}
    allowed: set[str] = set()
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            low = line.lower()
            if "marque" in low or "brand" in low:
                section = "brand"
            elif "interdit" in low or "banni" in low or "banned" in low:
                section = "banned"
            elif "autoris" in low or "allowed" in low:
                section = "allowed"
            else:
                section = ""
            continue
        item = re.sub(r"^[-*•]\s+", "", line)
        if not item or not section:
            continue
        if section == "brand":
            term = _clean_term(item)
            if term:
                brand.append(term)
        elif section == "banned":
            parts = _ARROW.split(item, maxsplit=1)
            if len(parts) == 2:
                en, fr = _clean_term(parts[0]).lower(), _clean_term(parts[1])
                if en and fr:
                    banned[en] = fr
        elif section == "allowed":
            for piece in re.split(r"[,;]", item):
                word = _clean_term(piece)
                if word:
                    allowed.add(word)

    if brand:
        glossary.brand_terms = brand
    glossary.banned.update(banned)
    glossary.allowed |= allowed
    return glossary


def load_glossary(client_id: str | None) -> Glossary:
    """Workspace glossary, or the defaults when the file does not exist."""
    if not client_id:
        return Glossary()
    try:
        from . import artifacts

        text = artifacts.read_context_file(client_id, GLOSSARY_FILENAME)
    except Exception:  # unknown file name, storage error: defaults are safe
        logger.debug("french glossary not readable for %s", client_id, exc_info=True)
        text = None
    return parse_glossary(text)


GLOSSARY_PLACEHOLDER = (
    "# Glossaire français\n\n"
    "## Termes de la marque\n"
    "- formule Découverte\n"
    "- formule Énergie\n"
    "- formule Gagnant\n\n"
    "## Mots interdits\n"
    "- bowl → bol\n"
    "- wrap → galette roulée\n"
    "- snack → collation\n"
    "- pack → formule\n"
    "- coaching → accompagnement\n"
    "- batch cooking → préparation des repas à l'avance\n\n"
    "## Mots autorisés\n"
    "- (noms propres, marques ou termes étrangers acceptés, séparés par des virgules)\n"
)

# ---------------------------------------------------------------------------
# Prompt blocks (written in French)
# ---------------------------------------------------------------------------


def _banned_lines(glossary: Glossary, limit: int = 60) -> str:
    return "\n".join(
        f"- {en} → {fr}" for en, fr in list(glossary.banned.items())[:limit]
    )


def _brand_lines(glossary: Glossary) -> str:
    return "\n".join(f"- « {t} »" for t in glossary.brand_terms)


_FIXED_HEADINGS = (
    ("Frequently Asked Questions", "Questions fréquentes"),
    ("Key takeaways", "À retenir"),
    ("Key Takeaways", "À retenir"),
    ("Table of Contents", "Sommaire"),
    ("Table of contents", "Sommaire"),
)


@lru_cache(maxsize=1)
def shared_labels() -> dict[str, str]:
    return json.loads((Path(__file__).parent / "prompts" / "french_labels.json").read_text(encoding="utf-8"))


def localize_model_input(text: str) -> str:
    """Translate known metadata at the model boundary, preserving URL/code spans."""
    current = text or ""
    for en, fr in sorted(shared_labels().items(), key=lambda item: len(item[0]), reverse=True):
        spans = _protected_spans(current)
        # Fixed field keys are an explicit protocol, not natural-language labels.
        spans.extend((m.start(), m.end()) for m in re.finditer(
            r"^[ \t]*(?:- )?[A-Z][A-Z0-9 /&()#–\-]+:", current, re.M))
        pattern = re.compile(rf"(?<!\w){re.escape(en)}(?!\w)")
        current = pattern.sub(lambda m: m.group() if _span_hit(m.start(), spans) else fr, current)
    return current


def prepare_model_data(text: str) -> str:
    """Hide reference-only journal titles behind a French display field.

    Original titles stay in stored research for citation review, not in drafting input.
    Never infer a publisher relationship from a journal name.
    """
    display = re.search(r"^[ \t]*-?[ \t]*SOURCE DISPLAY:[ \t]*(.+)$", text or "", re.M)
    label = display[1].strip() if display else "la publication citée"
    text = re.sub(r"^([ \t]*-?[ \t]*)(?:JOURNAL(?: NAME)?|SOURCE TITLE|ORIGINAL TITLE):[^\n]*$",
                  lambda m: m[1] + "PUBLICATION : " + label, text or "", flags=re.M)
    return localize_model_input(text)


def canonicalize_research_headings(text: str) -> str:
    # Legacy parsers read these headings; translate them back only in stored metadata.
    inverse = {v: k for k, v in shared_labels().items()
               if k[:1].isupper() and not k.isupper()
               and k not in {"Key takeaways", "Frequently Asked Questions"}}
    return re.sub(r"^(## )(.+)$", lambda m: m[1] + inverse.get(m[2], m[2]), text, flags=re.M)


def localize_step_prompt(text: str) -> str:
    """Swap the English headings written into a step template for the French ones.

    Lines that already show the French form next to the English one (« EN … / FR … »
    comparisons) are left alone. Upper-case field labels (KEY TAKEAWAYS NOTE) are
    never touched: the pipeline parses them.
    """
    from . import prompts
    translated = prompts.french_template(text)
    if translated is not None:
        return localize_model_input(translated)
    out: list[str] = []
    for line in (text or "").split("\n"):
        if "Questions fréquentes" in line or "À retenir" in line:
            out.append(line)
            continue
        for en, fr in _FIXED_HEADINGS:
            line = line.replace(en, fr)
        # Count examples in templates ("180–220 words") must not teach English "words".
        line = re.sub(r"(?i)(\d[\d,]*(?:\s*[–-]\s*\d[\d,]*)?)\s+words\b", r"\1 mots", line)
        out.append(line)
    return "\n".join(out)


KEYWORD_RULE_STRICT = (
    "Mots-clés : insérez un mot-clé uniquement dans une phrase française "
    "grammaticalement correcte. Si un mot-clé ne s'intègre pas naturellement, "
    "reformulez-le (ou reformulez la phrase autour de lui : article, accord, "
    "préposition, verbe conjugué) au lieu de le coller tel quel. Le mot-clé principal "
    "garde sa forme exacte, une seule fois dans les 100 premiers mots : construisez "
    "alors une vraie phrase française autour de lui. Un mot-clé secondaire peut être "
    "décliné ou reformulé en français correct."
)

KEYWORD_RULE_NATURAL = (
    "Mots-clés : insérez un mot-clé uniquement dans une phrase française "
    "grammaticalement correcte. Si un mot-clé ne s'intègre pas naturellement, "
    "reformulez-le (ou reformulez la phrase autour de lui) au lieu de le coller tel quel. "
    "Le mot-clé principal garde sa forme exacte dans le H1 et au moins une fois dans les "
    "100 premiers mots ; des reprises exactes plus loin sont autorisées si elles restent "
    "naturelles (plafond layout / densité), sans bourrage ni répétitions consécutives dans "
    "le même paragraphe. Les secondaires peuvent apparaître là où c'est naturel."
)

# Backward-compatible alias (strict / default behaviour).
KEYWORD_RULE = KEYWORD_RULE_STRICT


def keyword_rule_for_mode(mode: str | None = None) -> str:
    value = (mode or "strict").strip().lower()
    if value == "natural":
        return KEYWORD_RULE_NATURAL
    return KEYWORD_RULE_STRICT


def system_block(glossary: Glossary | None = None) -> str:
    """Top-of-system French rule block (used for every step of a French run)."""
    from . import config

    mode = str(getattr(config, "KEYWORD_RULE_MODE", "strict") or "strict").strip().lower()
    kw_rule = keyword_rule_for_mode(mode)
    g = glossary or Glossary()
    first_brand = g.brand_terms[0] if g.brand_terms else "formule Découverte"
    return (
        "=== RÈGLE DE LANGUE (PRIORITAIRE ET NON NÉGOCIABLE) ===\n"
        f"{FRENCH_RULE}\n\n"
        "Cette règle couvre tout ce que vous écrivez : titre H1, intertitres, listes, "
        "tableaux (en-têtes et cellules), FAQ (questions et réponses), légendes et "
        "textes alternatifs des images, appels à l'action, titre et description méta, "
        "ainsi que les briefs, plans et notes destinés à l'équipe.\n\n"
        "Les documents fournis peuvent contenir des termes anglais (noms de champs, "
        "jargon, titres de concurrents). Ne les recopiez jamais : traduisez ou "
        "reformulez en français. Seuls restent tels quels les noms propres, les noms "
        "de marque, les sigles usuels (SEO, FAQ, URL) et les balises techniques du "
        "format (par exemple ---DRAFT START---, IMAGE:, INTERNAL:), qui ne sont pas "
        "du texte lu par le lecteur.\n"
        "Les listes de mots interdits en anglais présentes dans d'autres consignes ne "
        "s'appliquent pas : suivez la liste française ci-dessous.\n\n"
        "MOTS INTERDITS (n'écrivez jamais le mot de gauche, écrivez celui de droite) :\n"
        f"{_banned_lines(g)}\n\n"
        "GLOSSAIRE DE LA MARQUE (employez ces termes exacts, avec cette orthographe et "
        "cette majuscule ; n'en inventez aucun autre) :\n"
        f"{_brand_lines(g)}\n"
        f"N'écrivez jamais « pack », « offre », « forfait » ni « menu » à la place de "
        f"« formule » (par exemple, pas « pack Découverte » : écrivez « {first_brand} »).\n\n"
        "JARGON DANS LES BRIEFS ET LES PLANS : le modèle recopie ce qu'il lit. Écrivez "
        "« regroupement thématique » (pas « cluster »), « étiquette » (pas « tag »), "
        "« remplacement » (pas « swap »), « à retenir » (pas « key takeaways »), "
        "« accroche » (pas « hook »), « page d'atterrissage » (pas « landing page »).\n\n"
        f"{kw_rule}\n\n"
        "Si vous n'avez pas assez d'informations pour écrire une partie, reprenez la "
        "recherche fournie ou précisez-le franchement : n'écrivez jamais de texte "
        "générique de remplissage ni de marqueur du type [À COMPLÉTER].\n"
        "=== FIN DE LA RÈGLE DE LANGUE ===\n"
    )


STYLE_RULE = (
    "Style : au moins 30 % des phrases contiennent un connecteur (ainsi, en effet, par "
    "ailleurs, en revanche, donc, toutefois, cependant, ensuite, enfin, par exemple, car), "
    "mais jamais « de plus », que Yoast ne reconnaît pas. Ne commencez jamais trois "
    "phrases de suite par le même mot. Texte alternatif de chaque image : une phrase "
    "descriptive de 8 à 15 mots, sans trait d'union ni tiret. Exactement deux appels à "
    "l'action : un entre deux sections, un à la fin, aucun au début de l'article. "
    + KEYWORD_RULE
)

_STEP_DIRECTIVES: dict[str, str] = {
    "topic_card": (
        "Fiche sujet : écrivez les valeurs en français. Les étiquettes de champs en "
        "majuscules restent inchangées car le système les lit."
    ),
    "assignment_brief": (
        "Brief : rédigez tout en français, y compris les consignes au rédacteur. Les "
        "étiquettes de champs en MAJUSCULES (ARTICLE TITLE, PRIMARY KEYWORD…) restent "
        "identiques car le système les lit, mais tout ce qui suit les deux-points est "
        "en français : titres, intertitres proposés, thème de la FAQ, ton, notes. "
        "Aucun jargon anglais (cluster, tag, swap, key takeaways, hook…)."
    ),
    "outline": (
        "Plan : intertitres, notes de section, plan de la FAQ et consignes d'images "
        "entièrement en français. Les étiquettes en MAJUSCULES restent inchangées. "
        "Aucun jargon anglais."
    ),
    "draft": (
        "Brouillon : article 100 % français. Titre, intertitres (« À retenir », "
        "« Questions fréquentes »), tableaux, FAQ, textes alternatifs des images et "
        "appels à l'action en français. Chaque réponse de FAQ répond réellement à sa "
        "question, en 2 à 4 phrases françaises. Utilisez les termes exacts du glossaire. "
        + STYLE_RULE
    ),
    "supporting_posts": (
        "Articles satellites : 100 % français, mêmes règles que l'article principal "
        "(titres, tableaux, FAQ, méta). Termes de marque exacts."
    ),
    "fact_check": (
        "Vérification : l'article corrigé reste 100 % français. Corrigez aussi tout mot "
        "anglais, mot interdit ou terme de marque incorrect que vous rencontrez. Le "
        "rapport de vérification est lui aussi rédigé en français."
    ),
    "final_output": (
        "Version finale : article 100 % français, y compris appels à l'action, légendes, "
        "tableaux et FAQ. Corrigez au passage tout mot anglais ou mot interdit restant. "
        "Chaque réponse de FAQ doit répondre à sa question. "
        + STYLE_RULE
    ),
    "meta_seo": (
        "Méta : titres et descriptions méta 100 % en français, sans mot anglais, avec "
        "les termes de marque exacts."
    ),
    "research_audit": (
        "Audit : rédigez les décisions et les questions de FAQ approuvées en français."
    ),
    "research": "Analyse : rédigez les synthèses et recommandations en français.",
}


def step_directive(step_name: str, glossary: Glossary | None = None) -> str:
    """Short French reminder appended after the step prompt (most recent instruction)."""
    g = glossary or Glossary()
    specific = _STEP_DIRECTIVES.get(step_name, "")
    brand = " / ".join(g.brand_terms) if g.brand_terms else ""
    lines = [f"=== RAPPEL : LANGUE FRANÇAISE ===", FRENCH_RULE]
    if specific:
        lines.append(specific)
    if brand:
        lines.append(f"Termes de marque exacts : {brand}.")
    lines.append(
        "Relisez avant de répondre : aucun mot anglais, aucun mot de la liste des mots "
        "interdits, aucun texte provisoire."
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

_CODE_FENCE = re.compile(r"```[\s\S]*?```")
_SCRIPT_STYLE = re.compile(r"<(script|style)\b[\s\S]*?</\1>", re.I)
_HTML_COMMENT = re.compile(r"<!--[\s\S]*?-->")
_HTML_TAG = re.compile(r"<[^>]+>")
_STEP_MARKER = re.compile(r"^\s*-{3}[A-Z0-9 ()/\-]+-{3}\s*$", re.M)
_LABEL_PREFIX = re.compile(r"^(\s*(?:[-*]\s+)?)[A-Z][A-Z0-9 /&\-]{2,}:\s*", re.M)
_H_LABEL = re.compile(r"^(\s*(?:[-*]\s+)?)H[1-6]:\s*", re.M)
_MD_IMAGE_TARGET = re.compile(r"(!\[[^\]]*\])\([^)]*\)")
_MD_LINK_TARGET = re.compile(r"(\[[^\]]*\])\([^)]*\)")
_BARE_URL = re.compile(r"https?://\S+|www\.\S+", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_TOKEN = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*(?:-[^\W\d_]+)*", re.UNICODE)
_SENTENCE_END = set(".!?\n#|>*-:")

_VERB_ENDINGS = ("ez", "ons", "ent", "ais", "ait", "ions", "iez", "aient", "ant")


def prose_for_scan(text: str, *, structural: bool = False) -> str:
    """Reduce markdown/HTML to the words a reader would see.

    Keeps headings, table cells, FAQ, link anchors and image alt text. Drops URLs,
    link/image targets, code fences, scripts, pipeline markers, and (for briefs and
    outlines) the upper-case field labels the system parses.
    """
    t = text or ""
    t = _mask_protected(t)
    t = _SCRIPT_STYLE.sub(" ", t)
    t = _HTML_COMMENT.sub(" ", t)
    t = _CODE_FENCE.sub(" ", t)
    t = _STEP_MARKER.sub(" ", t)
    t = _MD_IMAGE_TARGET.sub(r"\1", t)
    t = _MD_LINK_TARGET.sub(r"\1", t)
    t = re.sub(r"</?(?:p|div|br|li|tr|h[1-6]|table|ul|ol|section|article)\b[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"</t[dh]>", " | ", t, flags=re.I)
    t = _HTML_TAG.sub(" ", t)
    t = _html.unescape(t)
    t = _EMAIL.sub(" ", t)
    t = _BARE_URL.sub(" ", t)
    if structural:
        for label in shared_labels():
            if label in {"Frequently Asked Questions", "Key takeaways", "KEY TAKEAWAYS"}:
                continue
            t = re.sub(rf"^## {re.escape(label)}[ \t]*$", "", t, flags=re.M)
        t = _H_LABEL.sub(r"\1", t)
        t = _LABEL_PREFIX.sub(r"\1", t)
    return t


def _strip_accents(word: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", word) if unicodedata.category(c) != "Mn"
    )


@lru_cache(maxsize=1)
def _spellcheckers():
    try:
        from spellchecker import SpellChecker
    except ImportError:
        logger.warning(
            "pyspellchecker is not installed: French spelling check is OFF. "
            "Run: pip install -r requirements.txt"
        )
        return None, None
    return SpellChecker(language="fr"), SpellChecker(language="en")


def spellcheck_available() -> bool:
    return _spellcheckers()[0] is not None


def _context(text: str, start: int, end: int, radius: int = 28) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    return text[left:right]


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in re.split(r"[\s\-]+", phrase.strip()) if w]
    body = r"[\s\-]+".join(words)
    plural = "" if phrase.strip().endswith("s") else "(?:s|x)?"
    return re.compile(rf"(?<![\w]){body}{plural}(?![\w])", re.I)


# Protect citation names as phrases, never their individual component words.
# Acronyms are exact-case entries: FAQ is allowed; an arbitrary uppercase sentence is not.
FIXED_TERMS = ("Nature", "Wiley", "Elsevier", "Springer", "The Lancet",
               "New England Journal of Medicine", "British Journal of Nutrition",
               "American Journal of Clinical Nutrition", "International Journal of Obesity", "E-E-A-T",
               "H1", "H2", "H3", "FAQ", "SEO", "URL", "HTML", "PDF", "kcal", "yo-yo")
_PROTECTED_SPAN = re.compile(
    r'```[\s\S]*?```|~~~[\s\S]*?~~~|`+[^`\n]*`+'
    r'|!?\[[^\]\n]*\]\([^)]*\)|<a\b[^>]*>[\s\S]*?</a>'
    r'|https?://[^\s)\]>"\']+|«[^»\n]+»|“[^”\n]+”|"[^"\n]+"', re.I,
)


def _protected_spans(text: str, glossary: Glossary | None = None) -> list[tuple[int, int]]:
    spans = [(m.start(), m.end()) for m in _PROTECTED_SPAN.finditer(text or "")]
    g = glossary or Glossary()
    for term in (*FIXED_TERMS, *g.allowed):
        flags = 0 if any(c.isupper() for c in term) else re.I
        pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", flags)
        spans.extend((m.start(), m.end()) for m in pattern.finditer(text))
    return spans


def _mask_protected(text: str, glossary: Glossary | None = None) -> str:
    chars = list(text)
    for start, end in _protected_spans(text, glossary):
        for i in range(start, end):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def _span_hit(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(s <= pos < e for s, e in spans)


def apply_glossary_replacements(text: str, glossary: Glossary | None = None) -> str:
    """Replace banned English words/phrases and brand-term slips. No LLM."""
    g = glossary or Glossary()
    if not (text or "").strip():
        return text
    current = text

    def _replace_match(pattern: re.Pattern[str], repl: str, src: str) -> str:
        chunks: list[str] = []
        cursor = 0
        local_protected = _protected_spans(src, g)
        for m in pattern.finditer(src):
            if any(m.start() < e and m.end() > a for a, e in local_protected):
                continue
            chunks.append(src[cursor : m.start()])
            chunks.append(repl)
            cursor = m.end()
        if not chunks:
            return src
        chunks.append(src[cursor:])
        return "".join(chunks)

    for en in sorted(g.banned, key=len, reverse=True):
        fr = (g.banned.get(en) or "").strip()
        if not fr or en.lower() in g.allowed:
            continue
        current = _replace_match(_phrase_pattern(en), fr, current)

    alt = "|".join(_BRAND_ALT_NOUNS)
    for term in g.brand_terms:
        parts = term.split(None, 1)
        if len(parts) != 2:
            continue
        _prefix, name = parts
        current = _replace_match(
            re.compile(rf"(?<!\w)(?:{alt})s?\s+{re.escape(name)}(?!\w)", re.I),
            term,
            current,
        )
        canonical = term
        src = current
        chunks: list[str] = []
        cursor = 0
        for m in re.finditer(rf"(?<!\w){re.escape(canonical)}(?!\w)", src, re.I):
            found = m.group(0)
            if _span_hit(m.start(), _protected_spans(src, g)):
                continue
            if found == canonical:
                continue
            at_start = m.start() == 0 or src[: m.start()].rstrip()[-1:] in ".!?\n#*-|>:"
            repl = (
                canonical[0].upper() + canonical[1:]
                if at_start and canonical
                else canonical
            )
            chunks.append(src[cursor : m.start()])
            chunks.append(repl)
            cursor = m.end()
        if chunks:
            chunks.append(src[cursor:])
            current = "".join(chunks)

    def _heading_repl(m: re.Match[str]) -> str:
        title = m.group(2).strip()
        low = title.lower().replace("’", "'")
        suggestion = ""
        for en, fr in g.banned.items():
            if " " in en and _phrase_pattern(en).fullmatch(low.strip(" ?!.:")):
                suggestion = fr
                break
        if not suggestion:
            return m.group(0)
        hashes = m.group(1)
        cap = suggestion[0].upper() + suggestion[1:] if suggestion else title
        return f"{hashes} {cap}"

    return re.sub(r"^(#{1,6})\s+(.+?)\s*$", _heading_repl, current, flags=re.M)


def _scan_banned(text: str, glossary: Glossary) -> tuple[list[FrenchIssue], list[tuple[int, int]]]:
    issues: list[FrenchIssue] = []
    spans: list[tuple[int, int]] = []
    # Longest phrases first so « batch cooking » wins over « batch ».
    for en in sorted(glossary.banned, key=len, reverse=True):
        fr = glossary.banned[en]
        matches = [
            m
            for m in _phrase_pattern(en).finditer(text)
            if not any(s <= m.start() < e for s, e in spans)
        ]
        if not matches:
            continue
        if en.lower() in glossary.allowed:
            continue
        for m in matches:
            spans.append((m.start(), m.end()))
        first = matches[0]
        issues.append(
            FrenchIssue(
                "fr_banned_word",
                en,
                fr,
                _context(text, first.start(), first.end()),
                len(matches),
            )
        )
    return issues, spans


def _scan_brand_terms(text: str, glossary: Glossary) -> list[FrenchIssue]:
    issues: list[FrenchIssue] = []
    for term in glossary.brand_terms:
        parts = term.split(None, 1)
        if len(parts) != 2:
            continue
        prefix, name = parts
        # 1) Same words, wrong capitalisation (« formule découverte », « Formule Découverte » mid-sentence).
        for m in re.finditer(
            rf"(?<!\w){re.escape(prefix)}\s+{re.escape(name)}(?!\w)", text, re.I
        ):
            found = re.sub(r"\s+", " ", m.group(0))
            sentence_start = m.start() == 0 or text[:m.start()].rstrip()[-1:] in ".!?\n#*-|>:"
            ok = found == term or (
                sentence_start and found[0].upper() + found[1:] == found
                and found[0].lower() + found[1:] == term
            )
            if not ok:
                issues.append(
                    FrenchIssue(
                        "fr_brand_term",
                        found,
                        term,
                        _context(text, m.start(), m.end()),
                    )
                )
        # 2) Another noun in front of the brand name (« pack Découverte »).
        alt = "|".join(_BRAND_ALT_NOUNS)
        for m in re.finditer(
            rf"(?<!\w)(?:{alt})s?\s+{re.escape(name)}(?!\w)", text, re.I
        ):
            issues.append(
                FrenchIssue(
                    "fr_brand_term",
                    re.sub(r"\s+", " ", m.group(0)),
                    term,
                    _context(text, m.start(), m.end()),
                )
            )
    return issues


_TEMPLATE_VAR_LABEL = "variable {{…}} non remplacée"
_POSITIONAL_VAR = re.compile(r"\{\{\s*\d+\s*\}\}")
_CODE_SPAN = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~|`+[^`\n]*`+")


def _placeholder_matches(label: str, pattern: re.Pattern[str], source: str) -> list[re.Match[str]]:
    matches = list(pattern.finditer(source or ""))
    if label != _TEMPLATE_VAR_LABEL or not matches:
        return matches
    # {{1}} is Meta/WhatsApp template syntax; {{…}} inside code is documentation.
    code = [(c.start(), c.end()) for c in _CODE_SPAN.finditer(source)]
    return [
        m for m in matches
        if not _POSITIONAL_VAR.fullmatch(m.group(0)) and not _span_hit(m.start(), code)
    ]


def _scan_placeholders(raw_text: str, text: str) -> list[FrenchIssue]:
    issues: list[FrenchIssue] = []
    seen: set[str] = set()
    for label, pattern in _PLACEHOLDER_PATTERNS:
        for source in (raw_text, text):
            found = _placeholder_matches(label, pattern, source)
            m = found[0] if found else None
            if m and label not in seen:
                seen.add(label)
                issues.append(
                    FrenchIssue(
                        "fr_placeholder",
                        label,
                        "",
                        _context(source, m.start(), m.end()),
                        len(found),
                    )
                )
                break
    return issues


# Words cut by an apostrophe (jusqu'à, lorsqu'il, aujourd'hui) are not words on their own.
_ELISION_STEMS = frozenset(
    {"jusqu", "lorsqu", "puisqu", "quelqu", "presqu", "quoiqu", "aujourd", "prud"}
)


_HEADING_LINE = re.compile(r"^[ \t]*#{1,6}[ \t]+(.+?)[ \t#]*$", re.M)


def _scan_english_headings(text: str, glossary: Glossary) -> list[FrenchIssue]:
    """Headings written in English (« Frequently Asked Questions », « Our Story »).

    A heading is English when at least half of its words are English-only words or
    belong to a banned English phrase. Headings usually come from a fixed template, so
    this reports the whole heading, not just one word.
    """
    allowed = {w for w in glossary.allowed if w == w.lower()}
    issues: list[FrenchIssue] = []
    for m in _HEADING_LINE.finditer(text):
        title = re.sub(r"[*_`]+", "", m.group(1)).strip()
        if not title:
            continue
        low = title.lower().replace("’", "'")
        tokens = [t.lower().replace("’", "'") for t in _TOKEN.findall(title)]
        tokens = [t for t in tokens if len(t) > 1 and t not in allowed]
        if not tokens:
            continue
        banned_words: set[str] = set()
        suggestion = ""
        for en, fr in glossary.banned.items():
            if " " in en and _phrase_pattern(en).search(low):
                banned_words.update(en.split())
                if _phrase_pattern(en).fullmatch(low.strip(" ?!.:")):
                    suggestion = fr
        english = sum(
            1
            for t in tokens
            if t in ENGLISH_ONLY or t in banned_words
            or any(p in ENGLISH_ONLY for p in re.split(r"['\-]", t))
        )
        if english and english * 2 >= len(tokens):
            issues.append(
                FrenchIssue(
                    "fr_english_heading",
                    title,
                    suggestion,
                    _context(text, m.start(1), m.end(1), radius=0),
                )
            )
    return issues


def _is_name_position(text: str, start: int, token: str) -> bool:
    """True for a capitalised word in the middle of a sentence (likely a proper noun)."""
    if not token[:1].isupper() or token.isupper():
        return False
    i = start - 1
    while i >= 0 and text[i] in " \t":
        i -= 1
    return i >= 0 and text[i] not in _SENTENCE_END


def scan_french(
    text: str,
    *,
    glossary: Glossary | None = None,
    spelling: bool = True,
    english: bool = True,
    banned: bool = True,
    placeholders: bool = True,
    structural: bool = False,
) -> list[FrenchIssue]:
    """Scan French copy. Returns issues; an empty list means the text is clean."""
    g = glossary or Glossary()
    raw = text or ""
    if not raw.strip():
        return []
    prose = prose_for_scan(_mask_protected(raw, g), structural=structural)
    issues: list[FrenchIssue] = []
    spans: list[tuple[int, int]] = []

    if placeholders:
        issues.extend(_scan_placeholders(raw, prose))
    if banned:
        banned_issues, spans = _scan_banned(prose, g)
        issues.extend(banned_issues)
        issues.extend(_scan_brand_terms(prose, g))

    allowed = {w for w in g.allowed if w == w.lower()}
    fr_spell, en_spell = _spellcheckers() if (spelling or english) else (None, None)

    english_hits: dict[str, list[int]] = {}
    for m in _ENGLISH_DATE_ABBR.finditer(prose):
        if english:
            issues.append(
                FrenchIssue(
                    "fr_english_word",
                    m.group(0),
                    "sept., oct., janv., févr., avr., août, déc. (abréviations françaises)",
                    _context(prose, m.start(), m.end()),
                )
            )

    spell_candidates: dict[str, list[tuple[int, str]]] = {}
    for m in _TOKEN.finditer(prose):
        token = m.group(0)
        start = m.start()
        if any(s <= start < e for s, e in spans):
            continue
        low = token.lower().replace("’", "'")
        if low in allowed:
            continue
        parts = [p for p in re.split(r"['\-]", low) if p]
        if english:
            hit = next((p for p in parts if p in ENGLISH_ONLY and p not in allowed), None)
            if hit is None and low in ENGLISH_ONLY:
                hit = low
            if hit is not None:
                english_hits.setdefault(hit, []).append(start)
                continue
        for part in parts:
            if len(part) < 4 or part in allowed or part in _ELISION_STEMS:
                continue
            if _is_name_position(prose, start, token):
                continue
            spell_candidates.setdefault(part, []).append((start, token))

    for word, starts in english_hits.items():
        first = starts[0]
        issues.append(
            FrenchIssue(
                "fr_english_word",
                word,
                g.banned.get(word, ""),
                _context(prose, first, first + len(word)),
                len(starts),
            )
        )

    if (spelling or english) and fr_spell is not None and spell_candidates:
        words = list(spell_candidates)
        unknown = fr_spell.unknown(words)
        for word in sorted(unknown):
            positions = spell_candidates[word]
            first = positions[0][0]
            # A second layer for English words missing from the curated list: unknown
            # in French but a common English word.
            if english and en_spell is not None and word not in g.banned:
                en_freq = en_spell.word_usage_frequency(word)
                if en_freq * 1e6 >= 20 and en_spell.known([word]):
                    issues.append(
                        FrenchIssue(
                            "fr_english_word",
                            word,
                            "",
                            _context(prose, first, first + len(word)),
                            len(positions),
                        )
                    )
                    continue
            if not spelling:
                continue
            suggestion = _spelling_suggestion(fr_spell, word)
            if suggestion:
                issues.append(
                    FrenchIssue(
                        "fr_spelling",
                        word,
                        suggestion,
                        _context(prose, first, first + len(word)),
                        len(positions),
                    )
                )
    if english:
        heading_issues = _scan_english_headings(prose, g)
        if heading_issues:
            titles = " ".join(h.term.lower() for h in heading_issues)
            # The heading report already names the words of the heading: don't repeat
            # them one by one (unless they also occur elsewhere in the text).
            issues = [
                i
                for i in issues
                if not (
                    i.code in ("fr_english_word", "fr_banned_word")
                    and i.count == 1
                    and i.term.lower() in titles
                )
            ]
            issues = heading_issues + issues
    # Isolated ambiguous English tokens are diagnostics. Two adjacent English
    # tokens form a clear phrase and remain blocking, including uppercase prose.
    tokens = list(_TOKEN.finditer(prose))
    phrase_words: set[str] = set()
    for left, right in zip(tokens, tokens[1:]):
        if (left.group().lower() in ENGLISH_ONLY and right.group().lower() in ENGLISH_ONLY
                and re.fullmatch(r"[ \t]+", prose[left.end():right.start()])):
            phrase_words.update((left.group().lower(), right.group().lower()))
    from dataclasses import replace
    return [replace(i, severity="warning")
            if i.code == "fr_english_word" and i.term.lower() not in phrase_words
            else i for i in issues]


def blocking_issues(issues: list[FrenchIssue]) -> list[FrenchIssue]:
    return [i for i in issues if i.severity == "error"]


def _spelling_suggestion(fr_spell, word: str) -> str:
    """A confident correction, or '' (unknown words without one are not reported).

    Precision matters more than recall: a false alarm blocks an article. We only
    report (a) missing/wrong accents on a known word and (b) one-letter typos of a
    clearly common word.
    """
    try:
        near = fr_spell.edit_distance_1(word)
    except Exception:  # pragma: no cover - library internals
        return ""
    known = [c for c in fr_spell.known(near) if c != word]
    if not known:
        return ""
    stripped = _strip_accents(word)
    accent_variants = [c for c in known if _strip_accents(c) == stripped]
    pool = accent_variants or known
    best = max(pool, key=lambda c: fr_spell.word_usage_frequency(c))
    freq = fr_spell.word_usage_frequency(best) * 1e6
    if accent_variants:
        return best if freq >= 0.1 else ""
    if word.endswith(_VERB_ENDINGS):
        return ""
    return best if freq >= 2.0 else ""


# ---------------------------------------------------------------------------
# Mechanical glossary replace, then at most one snippet repair (never a full rewrite)
# ---------------------------------------------------------------------------


def repair_system_prompt(glossary: Glossary) -> str:
    return (
        "Vous êtes un correcteur éditorial francophone. Corrigez UNIQUEMENT les "
        "extraits listés. Renvoyez un tableau JSON "
        '[{"old": "...", "new": "..."}] et rien d\'autre.\n'
        f"{FRENCH_RULE}\n"
        "Ne réécrivez pas le reste du document. Conservez les liens, les chiffres "
        "et le sens. N'ajoutez aucun texte générique.\n"
        "Termes de marque exacts : "
        + (" / ".join(glossary.brand_terms) or "(aucun)")
        + ".\n"
        "Mots interdits et remplacements :\n"
        + _banned_lines(glossary)
    )


def repair_french_llm(
    text: str,
    issues: list[FrenchIssue],
    *,
    step_label: str,
    glossary: Glossary,
    max_tokens: int | None = None,
) -> str:
    from . import config as _config
    from .integrations import anthropic as claude

    if max_tokens is None:
        max_tokens = int(getattr(_config, "REPAIR_MAX_TOKENS", 1500) or 1500)

    excerpts: list[str] = []
    seen: set[str] = set()
    for issue in issues:
        snippet = (issue.context or issue.term or "").strip()
        if snippet not in text:
            protected_spans = _protected_spans(text, glossary)
            match = next((m for m in _phrase_pattern(issue.term).finditer(text)
                          if not _span_hit(m.start(), protected_spans)), None)
            if match:
                snippet = _context(text, match.start(), match.end())
            else:
                continue
        if len(snippet) < 3 or snippet in seen:
            continue
        seen.add(snippet)
        excerpts.append(snippet[:240])
        if len(excerpts) >= 8:
            break
    if not excerpts:
        return text
    user = (
        "Corrigez ces extraits (anglais, mot interdit, orthographe) :\n"
        f"{format_issues(issues, limit=20)}\n\n"
        "Extraits :\n"
        + json.dumps(excerpts, ensure_ascii=False, indent=2)
    )
    raw = claude.chat_complete(
        repair_system_prompt(glossary),
        user,
        step_label=f"{step_label} (correction du français)",
        max_tokens=max_tokens,
        temperature=0.2,
    ).strip()
    payload = _parse_json_array(raw)
    current = text
    for item in payload:
        if not isinstance(item, dict):
            continue
        old = str(item.get("old") or "").strip()
        new = str(item.get("new") or "").strip()
        if old and new and old in current:
            proposed = current.replace(old, new)
            from collections import Counter
            protected = lambda body: Counter(body[a:b] for a, b in _protected_spans(body, glossary))
            numbers = lambda body: re.findall(r"\d+(?:[.,]\d+)*", body)
            if protected(proposed) == protected(current) and numbers(proposed) == numbers(current):
                current = proposed
            else:
                logger.warning("%s: rejected repair that changed a protected span or number", step_label)
    return current


def _parse_json_array(raw: str) -> list:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def enforce_french_artifact(
    text: str,
    *,
    step_label: str,
    glossary: Glossary | None = None,
    spelling: bool = False,
    structural: bool = True,
    attempts: int | None = None,
    repair: Callable[[str, list[FrenchIssue]], str] | None = None,
) -> str:
    """Glossary replace in code; at most one snippet repair. Raise if still dirty."""
    from . import config as _config

    g = glossary or Glossary()
    tries = min(2, max(0, int(_config.QUALITY_RETRY_ATTEMPTS if attempts is None else attempts)))
    current = apply_glossary_replacements(text, g)
    issues: list[FrenchIssue] = []
    for attempt in range(tries + 1):
        issues = scan_french(current, glossary=g, spelling=spelling, structural=structural)
        for issue in issues:
            logger.warning("%s: French %s: %s", step_label, issue.severity, issue.message())
        issues = blocking_issues(issues)
        if not issues:
            if attempt:
                logger.info("%s: French check passed after %s repair(s)", step_label, attempt)
            return current
        from . import quality_execution
        budget = quality_execution.repair_budget.get()
        if attempt == tries or budget == 0:
            break
        if budget is not None:
            quality_execution.repair_budget.set(budget - 1)
        logger.warning(
            "%s: French check found %s issue(s) (attempt %s/%s): %s",
            step_label,
            len(issues),
            attempt + 1,
            tries,
            "; ".join(i.message() for i in issues[:5]),
        )
        fixer = repair or (
            lambda body, found: repair_french_llm(
                body, found, step_label=step_label, glossary=g
            )
        )
        from . import job_control
        job_control.raise_if_cancelled()
        try:
            repaired = fixer(current, issues)
        except job_control.JobCancelled:
            raise
        except Exception as exc:
            error = FrenchQualityError(step_label, issues, current)
            error.original_text = text
            raise error from exc
        if repaired and repaired.strip():
            current = apply_glossary_replacements(repaired, g)
    error = FrenchQualityError(step_label, issues, current)
    error.original_text = text
    raise error


__all__ = [
    "FRENCH_RULE",
    "GLOSSARY_FILENAME",
    "GLOSSARY_LABEL",
    "GLOSSARY_PLACEHOLDER",
    "Glossary",
    "FrenchIssue",
    "FrenchQualityError",
    "apply_glossary_replacements",
    "enforce_french_artifact",
    "format_issues",
    "load_glossary",
    "parse_glossary",
    "prose_for_scan",
    "scan_french",
    "spellcheck_available",
    "step_directive",
    "system_block",
]
