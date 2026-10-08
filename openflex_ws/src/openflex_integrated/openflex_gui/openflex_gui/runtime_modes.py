"""Runtime modes supported by the MRS Robot desktop application."""

REAL_MODE = "real"
SIM_MODE = "sim"
RUNTIME_MODES = frozenset({REAL_MODE, SIM_MODE})
SIMULATED_MODES = frozenset({SIM_MODE})


def is_simulated_mode(mode: str) -> bool:
    """Whether a mode must lock out physical robot controls."""
    return mode in SIMULATED_MODES
