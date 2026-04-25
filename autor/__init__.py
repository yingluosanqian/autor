"""autor — auto-research tool.

Grow a typed graph of research nodes with two flavours:

- **work node**  (`w<N>_<tag>/`): contains `code/` + `report.md`.
- **paper node** (`p<N>_<tag>/`): contains `abstract.md` + `key_idea.md`.

Each round of `autor run` an LLM worker picks one of three actions
against the current graph state, writes the resulting node, and a
reviewer checks the contract. See README.md.
"""

__version__ = "0.1.0"
