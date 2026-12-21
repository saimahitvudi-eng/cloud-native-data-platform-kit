"""Cloud-Native Data Platform Kit.

Dependency-light reliability checks for cloud-native data platforms:
batch data-quality validation, high-throughput service SLA / canary
evaluation, and ML feature-drift + promotion gates.
"""

from .mlops import drift_report, population_stability_index, promotion_gate
from .quality import validate_records
from .sla import compare_canary, evaluate_sla

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "validate_records",
    "evaluate_sla",
    "compare_canary",
    "population_stability_index",
    "drift_report",
    "promotion_gate",
]
