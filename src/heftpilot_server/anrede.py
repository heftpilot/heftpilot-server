"""Form of address per person (18.10.2026): "du" or "Sie", chosen with the
invitation (default: teachers Sie, everyone else du), changed by the
person under „Mein Konto“ or by a moderator on the members page. Pages
before signing in know nobody and use no address. The app keeps "du" –
it is for the children.

Pages: `{{ a("du-Text", "Sie-Text") }}` (the context knows `sie`); code:
`text(p, du, sie)`."""
from jinja2 import pass_context

DU, SIE = "du", "sie"
ANREDEN = {DU: "Du", SIE: "Sie"}


def vorgabe(rolle: str) -> str:
    return SIE if rolle == "lehrkraft" else DU


def sie(p) -> bool:
    """[p] a person or an invitation, or already the answer (bool); None:
    nobody known – du."""
    if isinstance(p, bool):
        return p
    return getattr(p, "anrede", DU) == SIE


def text(p, du: str, sie_: str) -> str:
    return sie_ if sie(p) else du


@pass_context
def waehlen(ctx, du: str, sie_: str) -> str:
    """The template function `a`."""
    return sie_ if ctx.get("sie") else du
