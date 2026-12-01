"""Compatibility alias for existing CQ2 cross-repository regression tests."""
import sys
import runner_hlt_v2_rpc as implementation
sys.modules[__name__]=implementation
