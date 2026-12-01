"""The synthetic rating master scale for the registered reporting portfolios.

Its assigned grade and unadjusted PD are two coordinates of each test rating.
The inverse lookup lets existing scenarios that specify a PD request that exact
rating; a new estimate requires a deliberate master-scale entry. The runtime
calculator never reverse-engineers a grade from a PD.
"""

from __future__ import annotations

# Explicit firm-model assumptions belonging only to these test books.
TEST_GRADE = {
    0.0004: "G01",
    0.0008: "G02",
    0.001: "G03",
    0.0015: "G04",
    0.003: "G05",
    0.0035: "G06",
    0.004: "G07",
    0.0045: "G08",
    0.005: "G09",
    0.006: "G10",
    0.0075: "G11",
    0.008: "G12",
    0.009: "G13",
    0.01: "G14",
    0.011: "G15",
    0.012: "G16",
    0.013: "G17",
    0.015: "G18",
    0.018: "G19",
    0.02: "G20",
    0.022: "G21",
    0.025: "G22",
    0.03: "G23",
    0.05: "G24",
}
