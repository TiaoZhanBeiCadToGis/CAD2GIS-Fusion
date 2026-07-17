"""Optional batch semantic disambiguation; never required by the core pipeline."""
from cad2gis.llm.client import OpenAICompatibleResolver, resolve_unresolved_candidates

__all__ = ["OpenAICompatibleResolver", "resolve_unresolved_candidates"]
