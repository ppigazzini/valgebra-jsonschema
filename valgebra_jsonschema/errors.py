"""The refusals every module of the package raises.

`Unsupported` is a schema, or a part of one, the package does not translate, and
`UnsupportedDialect` a document whose ``$schema`` names a dialect it does not read. The module
imports nothing of the package, so any module can import it without a cycle.
"""

from __future__ import annotations


class Unsupported(ValueError):  # noqa: N818 - the name is the sentence a caller reads
    """A schema uses a keyword or form this compiler does not translate."""


class UnsupportedDialect(Unsupported):
    """A document's ``$schema`` names a dialect this compiler does not read.

    The Model Context Protocol has an implementation fail on such a schema with an error
    saying the dialect is not supported, so a server can tell it from a refused keyword.
    """
