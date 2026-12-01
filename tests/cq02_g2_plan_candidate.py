"""Compatibility alias for cross-repository fixture tests."""
import sys
import runner_hlt_v2_plan as implementation
sys.modules[__name__]=implementation
