"""Load the checkout even if its directory is a versioned GitHub archive."""
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
name = ROOT.name if ROOT.name.isidentifier() else "_hypnotion_under_test"
spec = importlib.util.spec_from_file_location(name, ROOT / "__init__.py")
hypnotion = importlib.util.module_from_spec(spec)
sys.modules[name] = hypnotion
spec.loader.exec_module(hypnotion)
