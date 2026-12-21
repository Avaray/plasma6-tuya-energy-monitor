"""Test dymny: wszystkie moduły szkieletu da się zaimportować."""

import importlib

import pytest

MODULES = [
    "energy_backend",
    "energy_backend.cloud",
    "energy_backend.config",
    "energy_backend.history",
    "energy_backend.livebuffer",
    "energy_backend.local",
    "energy_backend.main",
    "energy_backend.server",
    "energy_backend.store",
    "energy_backend.tuya",
    "energy_backend.tuya.api",
    "energy_backend.tuya.const",
    "energy_backend.tuya.exceptions",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    importlib.import_module(name)

