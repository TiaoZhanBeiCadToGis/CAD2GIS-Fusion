"""Shared command transport; importing it requires no QGIS or domain algorithms."""

from .bindings import IdentityBindings
from .mock import MockProvider
from .models import (
    CommandDescriptor,
    CommandError,
    CommandExecution,
    CommandPreview,
    CommandReceipt,
    CommandRequest,
    CommandResult,
    SelectionContext,
)
from .real import ReadSnapshot, RealCommandProvider
from .registry import COMMAND_IDS, CommandProvider, descriptors

__all__ = [
    "COMMAND_IDS",
    "CommandDescriptor",
    "CommandError",
    "CommandExecution",
    "CommandPreview",
    "CommandProvider",
    "CommandReceipt",
    "CommandRequest",
    "CommandResult",
    "IdentityBindings",
    "MockProvider",
    "ReadSnapshot",
    "RealCommandProvider",
    "SelectionContext",
    "descriptors",
]
