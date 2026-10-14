"""Shared command transport; importing it requires no QGIS or domain algorithms."""

from .models import (
    CommandDescriptor, CommandError, CommandExecution, CommandPreview,
    CommandReceipt, CommandRequest, CommandResult, SelectionContext,
)
from .mock import MockProvider
from .registry import COMMAND_IDS, CommandProvider, descriptors

__all__ = ["COMMAND_IDS", "CommandDescriptor", "CommandError", "CommandExecution",
           "CommandPreview", "CommandProvider", "CommandReceipt", "CommandRequest",
           "CommandResult", "MockProvider", "SelectionContext", "descriptors"]
