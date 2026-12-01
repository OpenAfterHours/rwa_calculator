"""PRA001 v4.1.1 published numeric layouts for the CCR and BA-CVA returns.

Source: Bank of England taxonomy, 1 January 2027, PRA001.
"""

C34_01_COLUMNS = {
    "0010": "Month 1 / Long derivative positions",
    "0020": "Month 1 / Short derivative positions",
    "0030": "Month 1 / Total",
    "0040": "Month 2 / Long derivative positions",
    "0050": "Month 2 / Short derivative positions",
    "0060": "Month 2 / Total",
    "0070": "Month 3 / Long derivative positions",
    "0080": "Month 3 / Short derivative positions",
    "0090": "Month 3 / Total",
}

C34_01_ROWS = {
    "0010": "Size of the derivative business",
    "0020": "On- and off-balance sheet derivatives",
    "0030": "(-) Credit derivatives that are recognised as internal hedges against non-trading book "
    "credit risk exposures",
    "0040": "Total assets",
    "0050": "Percentage of total assets",
}

C34_02_COLUMNS = {
    "0010": "Number of counterparties",
    "0020": "Number of transactions",
    "0030": "Notional amounts",
    "0040": "Current market value (CMV), positive",
    "0050": "Current market value (CMV), negative",
    "0060": "Variation margin (VM), received",
    "0070": "Variation margin (VM), posted",
    "0080": "Net independent collateral amount (NICA), received",
    "0090": "Net independent collateral amount (NICA), posted",
    "0100": "Replacement cost (RC)",
    "0110": "Potential future exposure  (PFE)",
    "0120": "Current exposure",
    "0130": "Effective expected positive exposure (EEPE)",
    "0140": "Alpha used for computing regulatory exposure value",
    "0150": "Exposure value pre-CRM",
    "0160": "Exposure value post-CRM",
    "0170": "Exposure value",
    "0180": "Exposure value / Positions treated with the CR standardised approach",
    "0190": "Exposure value / Positions treated with the CR IRB approach",
    "0200": "Risk weighted exposure amounts",
    "0210": "Risk weighted exposure amounts / Positions treated with the CR standardised approach",
    "0220": "Risk weighted exposure amounts / Positions treated with the CR IRB approach",
}

C34_02_ROWS = {
    "0010": "Original exposure method (for derivatives)",
    "0020": "Simplified standardised approach for CCR (simplified SA-CCR for derivatives)",
    "0030": "Standardised approach for CCR (SA-CCR for derivatives)",
    "0040": "IMM (for derivatives and SFTS)",
    "0050": "Securities financing transactions netting sets",
    "0060": "Derivatives and long settlement transactions netting sets",
    "0070": "From contractual cross-product netting sets",
    "0080": "Financial collateral simple method (for SFTS)",
    "0090": "Financial collateral comprehensive method (for SFTS)",
    "0100": "VAR for SFTS",
    "0110": "Total",
    "0120": "Of which: SWWR positions",
    "0130": "Margined business",
    "0140": "Unmargined business",
}

C34_02_CELLS = {
    "0010": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0100",
        "0110",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0020": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0060",
        "0070",
        "0080",
        "0090",
        "0100",
        "0110",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0030": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0060",
        "0070",
        "0080",
        "0090",
        "0100",
        "0110",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0040": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0120",
        "0130",
        "0140",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0050": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0120",
        "0130",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0060": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0120",
        "0130",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0070": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0120",
        "0130",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0080": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0090": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0100": (
        "0020",
        "0030",
        "0040",
        "0050",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0110": (
        "0010",
        "0020",
        "0030",
        "0040",
        "0050",
        "0150",
        "0160",
        "0170",
        "0180",
        "0190",
        "0200",
        "0210",
        "0220",
    ),
    "0120": ("0020", "0030", "0040", "0050", "0160", "0170", "0200"),
    "0130": ("0020", "0030", "0040", "0050", "0160", "0170", "0200"),
    "0140": ("0020", "0030", "0040", "0050", "0160", "0170", "0200"),
}

C34_03_COLUMNS = {
    "0010": "Currency",
    "0020": "Second currency in pair",
    "0030": "Number of transactions",
    "0040": "Notional amounts",
    "0050": "Current market value (CMV), positive",
    "0060": "Current market value (CMV), negative",
    "0070": "Add-on",
}

C34_03_ROWS = {
    "0010": "Total",
    "0020": "Of which: mapped to 2 risk categories",
    "0030": "Of which: mapped to 3 risk categories",
    "0040": "Of which: mapped to more than 3 risk categories",
    "0050": "Interest rate risk",
    "0060": "Of which: mapped exclusively to interest rate risk category",
    "0070": "Of which: largest currency",
    "0080": "Of which: 2nd largest currency",
    "0090": "Of which: 3rd largest currency",
    "0100": "Of which: 4th largest currency",
    "0110": "Of which: 5th largest currency",
    "0120": "Foreign exchange risk",
    "0130": "Of which: mapped exclusively to foreign exchange risk category",
    "0140": "Of which: largest currency pair",
    "0150": "Of which: 2nd largest currency pair",
    "0160": "Of which: 3rd largest currency pair",
    "0170": "Of which: 4th largest currency pair",
    "0180": "Of which: 5th largest currency pair",
    "0190": "Credit risk",
    "0200": "Of which: mapped exclusively to credit risk category",
    "0210": "Single-name transactions",
    "0220": "Multi-names transactions",
    "0230": "Equity risk",
    "0240": "Of which: mapped exclusively to equity risk category",
    "0250": "Single-name transactions",
    "0260": "Multi-names transactions",
    "0270": "Commodity risk",
    "0280": "Of which: mapped exclusively to commodity risk category",
    "0290": "Energy",
    "0300": "Metals",
    "0310": "Agricultural goods",
    "0320": "Climatic conditions",
    "0330": "Other commodities",
    "0340": "Other risks",
}

C34_03_CELLS = {
    "0010": ("0030", "0040", "0050", "0060", "0070"),
    "0020": ("0030", "0040", "0050", "0060"),
    "0030": ("0030", "0040", "0050", "0060"),
    "0040": ("0030", "0040", "0050", "0060"),
    "0050": ("0030", "0040", "0050", "0060", "0070"),
    "0060": ("0030", "0040", "0050", "0060"),
    "0070": ("0010", "0030", "0040", "0050", "0060", "0070"),
    "0080": ("0010", "0030", "0040", "0050", "0060", "0070"),
    "0090": ("0010", "0030", "0040", "0050", "0060", "0070"),
    "0100": ("0010", "0030", "0040", "0050", "0060", "0070"),
    "0110": ("0010", "0030", "0040", "0050", "0060", "0070"),
    "0120": ("0030", "0040", "0050", "0060", "0070"),
    "0130": ("0030", "0040", "0050", "0060"),
    "0140": ("0010", "0020", "0030", "0040", "0050", "0060", "0070"),
    "0150": ("0010", "0020", "0030", "0040", "0050", "0060", "0070"),
    "0160": ("0010", "0020", "0030", "0040", "0050", "0060", "0070"),
    "0170": ("0010", "0020", "0030", "0040", "0050", "0060", "0070"),
    "0180": ("0010", "0020", "0030", "0040", "0050", "0060", "0070"),
    "0190": ("0030", "0040", "0050", "0060", "0070"),
    "0200": ("0030", "0040", "0050", "0060"),
    "0210": ("0030", "0040", "0050", "0060"),
    "0220": ("0030", "0040", "0050", "0060"),
    "0230": ("0030", "0040", "0050", "0060", "0070"),
    "0240": ("0030", "0040", "0050", "0060"),
    "0250": ("0030", "0040", "0050", "0060"),
    "0260": ("0030", "0040", "0050", "0060"),
    "0270": ("0030", "0040", "0050", "0060", "0070"),
    "0280": ("0030", "0040", "0050", "0060"),
    "0290": ("0030", "0040", "0050", "0060", "0070"),
    "0300": ("0030", "0040", "0050", "0060", "0070"),
    "0310": ("0030", "0040", "0050", "0060", "0070"),
    "0320": ("0030", "0040", "0050", "0060", "0070"),
    "0330": ("0030", "0040", "0050", "0060", "0070"),
    "0340": ("0030", "0040", "0050", "0060", "0070"),
}

C34_08_COLUMNS = {
    "0010": "Collateral used in derivative transactions / Fair value of collateral received / "
    "Segregated / Initial margin",
    "0020": "Collateral used in derivative transactions / Fair value of collateral received / "
    "Segregated / Variation margin",
    "0030": "Collateral used in derivative transactions / Fair value of collateral received / "
    "Unsegregated / Initial margin",
    "0040": "Collateral used in derivative transactions / Fair value of collateral received / "
    "Unsegregated / Variation margin",
    "0090": "Collateral used in SFTs / Fair value of collateral received / Segregated / Initial "
    "margin",
    "0100": "Collateral used in SFTs / Fair value of collateral received / Segregated / Variation "
    "margin",
    "0110": "Collateral used in SFTs / Fair value of collateral received / Unsegregated / Initial "
    "margin",
    "0120": "Collateral used in SFTs / Fair value of collateral received / Unsegregated / Variation "
    "margin",
    "0130": "Collateral used in SFTs / Fair value of collateral received / Unsegregated / SFT "
    "security",
    "0050": "Collateral used in derivative transactions / Fair value of posted collateral / "
    "Segregated / Initial margin",
    "0060": "Collateral used in derivative transactions / Fair value of posted collateral / "
    "Segregated / Variation margin",
    "0070": "Collateral used in derivative transactions / Fair value of posted collateral / "
    "Unsegregated / Initial margin",
    "0080": "Collateral used in derivative transactions / Fair value of posted collateral / "
    "Unsegregated / Variation margin",
    "0140": "Collateral used in SFTs / Fair value of posted collateral / Segregated / Initial margin",
    "0150": "Collateral used in SFTs / Fair value of posted collateral / Segregated / Variation "
    "margin",
    "0160": "Collateral used in SFTs / Fair value of posted collateral / Unsegregated / Initial "
    "margin",
    "0170": "Collateral used in SFTs / Fair value of posted collateral / Unsegregated / Variation "
    "margin",
    "0180": "Collateral used in SFTs / Fair value of posted collateral / Unsegregated / SFT security",
}

C34_08_ROWS = {
    "0090": "Total",
    "0010": "Cash – domestic currency",
    "0020": "Cash – other currencies",
    "0030": "Domestic sovereign debt",
    "0040": "Other sovereign debt",
    "0050": "Government agency debt",
    "0060": "Corporate bonds",
    "0070": "Equity securities",
    "0080": "Other collateral",
}

C34_10_COLUMNS = {"0010": "Exposure value", "0020": "Risk weighted exposure amounts"}

C34_10_ROWS = {
    "0010": "Exposures to QCCPs (total)",
    "0020": "Exposures for trades at QCCPs (excluding initial margin and default fund contributions); "
    "of which",
    "0030": "(i) OTC derivatives",
    "0040": "(ii) Exchange-traded derivatives",
    "0050": "(iii) SFTs",
    "0060": "(iv) Netting sets where cross-product netting has been approved",
    "0070": "Segregated initial margin",
    "0080": "Non-segregated initial margin",
    "0090": "Prefunded default fund contributions",
    "0100": "Unfunded default fund contributions",
    "0110": "Exposures to non-QCCPs (total)",
    "0120": "Exposures for trades at non-QCCPs (excluding initial margin and default fund "
    "contributions); of which",
    "0130": "(i) OTC derivatives",
    "0140": "(ii) Exchange-traded derivatives",
    "0150": "(iii) SFTs",
    "0160": "(iv) Netting sets where cross-product netting has been approved",
    "0170": "Segregated initial margin",
    "0180": "Non-segregated initial margin",
    "0190": "Prefunded default fund contributions",
    "0200": "Unfunded default fund contributions",
}

OF34_07_COLUMNS = {
    "0010": "Exposure value",
    "0020": "Exposure-weighted average PD (post-input floor) (%)",
    "0030": "Number of obligors",
    "0040": "Exposure-weighted average LGD (%)",
    "0050": "Exposure-weighted average maturity (years)",
    "0060": "Risk-weighted exposure amount",
    "0070": "Density of risk-weighted exposure amounts",
}

OF25_METHODS_COLUMNS = {
    "0010": "Methodologies used by the firm (Yes/No):",
    "0020": "Date of PRA approval to use SA-CVA / notification submission date to use the Alternative "
    "Approach",
}

OF25_SUMMARY_COLUMNS = {
    "0010": "CVA RWAs",
    "0020": "CVA RWAs of which: Securities Financing Transactions (SFTs) only",
    "0030": "CVA capital requirements",
    "0040": "CVA capital requirements of which: SFTs only",
}

OF25_BA_COLUMNS = {"0010": "Capital requirement", "0020": "Components"}

OF25_METHODS_ROWS = {
    "0010": '"Reduced" BA-CVA',
    "0020": '"Full" BA-CVA',
    "0030": "SA-CVA",
    "0040": "Alternative approach",
}

OF25_SUMMARY_ROWS = {
    "0010": "All exposures subject to CVA capital requirements",
    "0020": "of which, using the SA-CVA",
    "0030": "of which, using the full BA-CVA",
    "0040": "of which, using the reduced BA-CVA",
    "0050": "of which, using the alternative approach",
}

OF25_FULL_ROWS = {
    "0010": "K-reduced",
    "0020": "Aggregation of systematic components",
    "0030": "Aggregation of idiosyncratic components",
    "0040": "K-hedged",
    "0050": "Aggregation of systematic components",
    "0060": "Aggregation of idiosyncratic components",
    "0070": "Aggregation of components reflecting hedge misalignment",
    "0080": "K-full",
    "0090": "Total",
    "0100": "For firms using the transitional described under rule 7.1(2): Total after applying the "
    "discount scalar",
}

OF25_REDUCED_ROWS = {
    "0010": "K-reduced",
    "0020": "Aggregation of systematic components",
    "0030": "Aggregation of idiosyncratic components",
    "0040": "Total",
    "0050": "For firms using the transitional described under rule 7.1(2): Total after applying the "
    "discount scalar",
}
