"""Compatibility alias for existing isolated CQ2 and cross-repository tests.
The implementation now lives in operations; this file adds no behavior.
"""
import sys
import runner_hlt_v2_contract as implementation
sys.modules[__name__]=implementation
