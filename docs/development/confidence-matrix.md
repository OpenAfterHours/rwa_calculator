# Confidence & Evidence Matrix

<!-- GENERATED FILE — DO NOT EDIT. Regenerate: uv run python scripts/generate_confidence_matrix.py -->

Per-article view of the **independent evidence layers** that already exist in this project, joined so a reader can see, for each regulatory article, whether it is backed by an implementation, a hand-derived golden, and/or a test — and where those layers disagree. **This page is generated** from those layers; a wrong row is a finding in one of the sources, never a docs edit.

## Evidence layers

| Layer | Source | Nature |
|---|---|---|
| **Code** | `tests/contracts/data/citation_snapshot.json` (`@cites` annotations) | citable anchor — a decorated function |
| **Pack** | resolved rulepacks via `rwa_calc.rulebook.resolve` | citable anchor — a cited regulatory value |
| **Source** | text scan of `src/rwa_calc/**/*.py` | implementation footprint — the article is named in production code (not necessarily `@cites`-annotated) |
| **Oracle** | `tests/oracle/expected_values.json` (`regulation` field) | a hand-derived golden (parenthetical contrast notes excluded) |
| **Tests** | text scan of `tests/**/*.py` | **heuristic** — a lexical citation match, not an executed link |

## Scoring rule

An article has a **citable anchor** when the *Code* (`@cites`) or *Pack* layer cites it — a machine-verifiable link. Being named in production *Source* is a **weaker signal**: usually an implementation footprint, but a docstring `References:` mention alone can also produce it. The tier is:

| Tier | Rule |
|---|---|
| **HIGH** | citable anchor **and** an oracle case exists |
| **MEDIUM** | citable anchor **and** a (heuristic) test reference, but no oracle case |
| **LOW** | citable anchor, but no oracle case and no test reference |
| **UNCITED** | no citable anchor, but named in production source — usually implemented yet un-annotated, though a `References:`-only mention lands here too (the SA-CCR cluster is here: watchfire's index omits those CRR articles, so `@cites` cannot be applied) |
| **GAP** | not implemented at all — cited only by the oracle and/or a test, with no code, pack, or source reference behind it |

Only **GAP** is an actionable coverage hole. **UNCITED** is a citation-debt signal, not a missing-implementation one.

Articles are grouped by the citing instrument and keyed by *base* article (`122` for a `122(2)` citation); the layers cite the same rule at different sub-reference granularity, so the machine-readable snapshot at `tests/contracts/data/confidence_snapshot.json` preserves the full member list per layer for audit.

Package version `0.5.1`. Resolved packs:

- **CRR** (`crr` @ 2026-01-01) — content hash `8b7079744f097bea`
- **Basel 3.1** (`b31` @ 2027-01-01) — content hash `87675aa90471c805`

## Summary

| Instrument | HIGH | MEDIUM | LOW | UNCITED | GAP | Total |
|---|---|---|---|---|---|---|
| CRR (Capital Requirements Regulation) | 35 | 74 | 9 | 33 | 15 | 166 |
| PS1/26 (PRA Policy Statement) | 27 | 58 | 5 | 28 | 8 | 126 |

## CRR (Capital Requirements Regulation)

| Art. | Code fns | Pack | Src | Oracle | Tests | Confidence |
|---|---|---|---|---|---|---|
| 1 | 0 | 0 | 0 | 0 | 1 | GAP |
| 2 | 0 | 0 | 0 | 0 | 1 | GAP |
| 4 | 3 | 1 | 18 | 0 | 11 | MEDIUM |
| 6 | 0 | 0 | 8 | 0 | 6 | UNCITED |
| 34 | 0 | 0 | 3 | 0 | 3 | UNCITED |
| 36 | 0 | 0 | 0 | 0 | 6 | GAP |
| 48 | 0 | 0 | 0 | 0 | 2 | GAP |
| 62 | 0 | 0 | 5 | 0 | 13 | UNCITED |
| 92 | 0 | 3 | 22 | 0 | 17 | MEDIUM |
| 99 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 107 | 3 | 0 | 14 | 0 | 13 | MEDIUM |
| 108 | 1 | 1 | 4 | 0 | 4 | MEDIUM |
| 109 | 1 | 0 | 5 | 0 | 1 | MEDIUM |
| 110 | 0 | 1 | 6 | 0 | 8 | MEDIUM |
| 111 | 11 | 7 | 25 | 0 | 46 | MEDIUM |
| 112 | 5 | 3 | 20 | 0 | 46 | MEDIUM |
| 113 | 3 | 2 | 11 | 0 | 16 | MEDIUM |
| 114 | 8 | 6 | 16 | 14 | 41 | HIGH |
| 115 | 8 | 10 | 10 | 3 | 14 | HIGH |
| 116 | 7 | 8 | 13 | 9 | 18 | HIGH |
| 117 | 4 | 2 | 11 | 3 | 23 | HIGH |
| 118 | 2 | 2 | 2 | 1 | 6 | HIGH |
| 119 | 1 | 1 | 4 | 0 | 1 | MEDIUM |
| 120 | 1 | 2 | 15 | 6 | 107 | HIGH |
| 121 | 8 | 3 | 13 | 9 | 39 | HIGH |
| 122 | 3 | 5 | 8 | 11 | 95 | HIGH |
| 123 | 11 | 9 | 26 | 2 | 41 | HIGH |
| 124 | 5 | 3 | 17 | 2 | 29 | HIGH |
| 125 | 4 | 5 | 25 | 2 | 43 | HIGH |
| 126 | 4 | 7 | 11 | 2 | 22 | HIGH |
| 127 | 2 | 4 | 9 | 2 | 17 | HIGH |
| 128 | 0 | 3 | 7 | 0 | 6 | MEDIUM |
| 129 | 3 | 2 | 6 | 2 | 7 | HIGH |
| 131 | 2 | 1 | 7 | 0 | 9 | MEDIUM |
| 132 | 0 | 0 | 2 | 0 | 3 | UNCITED |
| 132A | 0 | 0 | 0 | 0 | 2 | GAP |
| 132B | 0 | 0 | 0 | 0 | 1 | GAP |
| 133 | 3 | 4 | 10 | 2 | 16 | HIGH |
| 134 | 3 | 10 | 5 | 2 | 5 | HIGH |
| 135 | 1 | 0 | 3 | 0 | 0 | LOW |
| 136 | 1 | 0 | 4 | 0 | 0 | LOW |
| 137 | 3 | 2 | 5 | 0 | 9 | MEDIUM |
| 138 | 2 | 1 | 5 | 0 | 3 | MEDIUM |
| 139 | 2 | 1 | 5 | 0 | 3 | MEDIUM |
| 140 | 5 | 0 | 6 | 0 | 8 | MEDIUM |
| 141 | 1 | 0 | 1 | 0 | 0 | LOW |
| 142 | 3 | 2 | 6 | 0 | 9 | MEDIUM |
| 143 | 3 | 0 | 9 | 0 | 12 | MEDIUM |
| 147 | 10 | 6 | 26 | 0 | 43 | MEDIUM |
| 148 | 3 | 0 | 10 | 0 | 5 | MEDIUM |
| 150 | 2 | 0 | 5 | 0 | 8 | MEDIUM |
| 151 | 3 | 0 | 6 | 0 | 11 | MEDIUM |
| 153 | 18 | 12 | 35 | 15 | 90 | HIGH |
| 154 | 7 | 0 | 8 | 4 | 40 | HIGH |
| 155 | 10 | 4 | 11 | 3 | 27 | HIGH |
| 156 | 0 | 0 | 0 | 0 | 1 | GAP |
| 157 | 2 | 0 | 1 | 0 | 3 | MEDIUM |
| 158 | 0 | 4 | 11 | 0 | 18 | MEDIUM |
| 159 | 2 | 0 | 8 | 0 | 13 | MEDIUM |
| 160 | 4 | 1 | 12 | 2 | 28 | HIGH |
| 161 | 6 | 4 | 19 | 4 | 58 | HIGH |
| 162 | 7 | 18 | 16 | 3 | 40 | HIGH |
| 163 | 4 | 4 | 8 | 0 | 11 | MEDIUM |
| 164 | 5 | 5 | 11 | 0 | 16 | MEDIUM |
| 165 | 2 | 3 | 3 | 0 | 3 | MEDIUM |
| 166 | 4 | 7 | 10 | 1 | 37 | HIGH |
| 169 | 0 | 0 | 0 | 0 | 2 | GAP |
| 169A | 0 | 0 | 1 | 0 | 1 | UNCITED |
| 171 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 172 | 0 | 0 | 1 | 0 | 1 | UNCITED |
| 178 | 3 | 0 | 5 | 0 | 9 | MEDIUM |
| 180 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 181 | 0 | 1 | 6 | 0 | 3 | MEDIUM |
| 191A | 0 | 0 | 2 | 0 | 3 | UNCITED |
| 192 | 0 | 0 | 1 | 0 | 1 | UNCITED |
| 193 | 11 | 1 | 16 | 1 | 20 | HIGH |
| 194 | 3 | 0 | 3 | 0 | 4 | MEDIUM |
| 195 | 1 | 1 | 8 | 0 | 16 | MEDIUM |
| 197 | 6 | 0 | 10 | 19 | 22 | HIGH |
| 198 | 1 | 0 | 2 | 2 | 2 | HIGH |
| 199 | 1 | 0 | 2 | 0 | 15 | MEDIUM |
| 200 | 0 | 0 | 4 | 0 | 6 | UNCITED |
| 201 | 1 | 0 | 3 | 9 | 15 | HIGH |
| 202 | 1 | 0 | 2 | 0 | 3 | MEDIUM |
| 203 | 0 | 0 | 0 | 0 | 1 | GAP |
| 205 | 1 | 0 | 1 | 0 | 3 | MEDIUM |
| 206 | 1 | 0 | 1 | 0 | 1 | MEDIUM |
| 207 | 6 | 0 | 7 | 0 | 8 | MEDIUM |
| 211 | 1 | 0 | 1 | 0 | 3 | MEDIUM |
| 212 | 0 | 0 | 2 | 0 | 0 | UNCITED |
| 213 | 2 | 1 | 7 | 0 | 15 | MEDIUM |
| 215 | 1 | 0 | 3 | 0 | 1 | MEDIUM |
| 216 | 0 | 0 | 0 | 0 | 1 | GAP |
| 217 | 2 | 0 | 1 | 0 | 0 | LOW |
| 218 | 1 | 0 | 2 | 2 | 3 | HIGH |
| 219 | 3 | 2 | 13 | 0 | 19 | MEDIUM |
| 220 | 2 | 0 | 9 | 0 | 13 | MEDIUM |
| 221 | 0 | 0 | 2 | 0 | 1 | UNCITED |
| 222 | 4 | 9 | 5 | 22 | 15 | HIGH |
| 223 | 7 | 0 | 28 | 30 | 36 | HIGH |
| 224 | 6 | 13 | 11 | 33 | 49 | HIGH |
| 226 | 2 | 0 | 4 | 0 | 19 | MEDIUM |
| 227 | 0 | 2 | 3 | 0 | 1 | MEDIUM |
| 228 | 0 | 0 | 1 | 25 | 3 | UNCITED |
| 229 | 3 | 1 | 5 | 0 | 8 | MEDIUM |
| 230 | 3 | 7 | 21 | 0 | 35 | MEDIUM |
| 231 | 1 | 0 | 2 | 0 | 1 | MEDIUM |
| 232 | 6 | 2 | 7 | 0 | 3 | MEDIUM |
| 233 | 5 | 4 | 4 | 1 | 16 | HIGH |
| 233A | 0 | 0 | 0 | 0 | 1 | GAP |
| 234 | 1 | 0 | 3 | 0 | 4 | MEDIUM |
| 235 | 19 | 1 | 18 | 7 | 29 | HIGH |
| 236 | 1 | 0 | 1 | 0 | 8 | MEDIUM |
| 237 | 2 | 0 | 5 | 0 | 27 | MEDIUM |
| 238 | 4 | 3 | 6 | 0 | 15 | MEDIUM |
| 239 | 4 | 0 | 3 | 0 | 14 | MEDIUM |
| 244 | 2 | 2 | 5 | 0 | 4 | MEDIUM |
| 245 | 1 | 0 | 1 | 0 | 0 | LOW |
| 247 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 259 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 268 | 0 | 0 | 0 | 0 | 2 | GAP |
| 271 | 1 | 0 | 10 | 0 | 30 | MEDIUM |
| 272 | 0 | 0 | 14 | 0 | 27 | UNCITED |
| 273a | 0 | 0 | 1 | 0 | 3 | UNCITED |
| 274 | 4 | 4 | 18 | 0 | 67 | MEDIUM † |
| 275 | 0 | 0 | 8 | 0 | 45 | UNCITED † |
| 277 | 4 | 0 | 8 | 0 | 30 | MEDIUM |
| 277a | 0 | 6 | 9 | 0 | 25 | MEDIUM † |
| 278 | 3 | 4 | 6 | 0 | 29 | MEDIUM |
| 279 | 9 | 0 | 3 | 0 | 0 | LOW |
| 279a | 3 | 22 | 5 | 0 | 11 | MEDIUM |
| 279b | 0 | 4 | 5 | 0 | 39 | MEDIUM † |
| 279c | 0 | 10 | 4 | 0 | 30 | MEDIUM † |
| 280 | 1 | 26 | 4 | 0 | 25 | MEDIUM |
| 280a | 0 | 0 | 3 | 0 | 13 | UNCITED |
| 280b | 0 | 0 | 1 | 0 | 6 | UNCITED |
| 280c | 0 | 0 | 2 | 0 | 9 | UNCITED |
| 280f | 0 | 0 | 2 | 0 | 0 | UNCITED |
| 281 | 0 | 0 | 0 | 0 | 2 | GAP |
| 282 | 0 | 0 | 0 | 0 | 2 | GAP |
| 283 | 0 | 0 | 0 | 0 | 1 | GAP |
| 285 | 2 | 12 | 9 | 0 | 19 | MEDIUM † |
| 291 | 1 | 2 | 5 | 0 | 5 | MEDIUM |
| 295 | 0 | 0 | 3 | 0 | 18 | UNCITED |
| 300 | 0 | 0 | 3 | 0 | 1 | UNCITED |
| 301 | 0 | 0 | 2 | 0 | 3 | UNCITED |
| 305 | 0 | 0 | 2 | 0 | 0 | UNCITED |
| 306 | 5 | 4 | 16 | 0 | 15 | MEDIUM |
| 307 | 0 | 0 | 2 | 0 | 2 | UNCITED |
| 308 | 1 | 4 | 9 | 0 | 3 | MEDIUM |
| 309 | 1 | 0 | 3 | 0 | 3 | MEDIUM |
| 310 | 1 | 2 | 2 | 0 | 0 | LOW |
| 378 | 0 | 16 | 12 | 0 | 11 | MEDIUM |
| 379 | 0 | 4 | 3 | 0 | 3 | MEDIUM |
| 380 | 0 | 0 | 2 | 0 | 2 | UNCITED |
| 382 | 0 | 1 | 3 | 0 | 1 | MEDIUM |
| 384 | 0 | 0 | 3 | 0 | 1 | UNCITED |
| 430 | 0 | 1 | 1 | 0 | 1 | MEDIUM |
| 438 | 2 | 0 | 3 | 0 | 2 | MEDIUM |
| 439 | 0 | 0 | 2 | 0 | 3 | UNCITED |
| 444 | 4 | 0 | 7 | 0 | 1 | MEDIUM |
| 452 | 2 | 0 | 4 | 0 | 0 | LOW |
| 453 | 2 | 0 | 3 | 0 | 0 | LOW |
| 497 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 501 | 7 | 3 | 21 | 2 | 43 | HIGH |
| 501a | 3 | 0 | 4 | 1 | 10 | HIGH |

## PS1/26 (PRA Policy Statement)

| para. | Code fns | Pack | Src | Oracle | Tests | Confidence |
|---|---|---|---|---|---|---|
| 1 | 19 | 0 | 10 | 0 | 0 | LOW |
| 4 | 10 | 14 | 8 | 0 | 0 | LOW |
| 36 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 62 | 0 | 0 | 2 | 0 | 0 | UNCITED |
| 92 | 7 | 4 | 40 | 0 | 77 | MEDIUM |
| 107 | 1 | 0 | 7 | 0 | 7 | MEDIUM |
| 108 | 2 | 0 | 2 | 0 | 2 | MEDIUM |
| 110 | 0 | 0 | 2 | 0 | 1 | UNCITED |
| 110A | 3 | 1 | 6 | 0 | 5 | MEDIUM |
| 111 | 13 | 3 | 20 | 1 | 43 | HIGH |
| 112 | 5 | 0 | 12 | 0 | 15 | MEDIUM |
| 113 | 2 | 2 | 5 | 0 | 8 | MEDIUM |
| 114 | 5 | 1 | 12 | 2 | 36 | HIGH |
| 115 | 3 | 0 | 5 | 3 | 10 | HIGH |
| 116 | 4 | 0 | 8 | 2 | 16 | HIGH |
| 117 | 2 | 3 | 7 | 2 | 9 | HIGH |
| 118 | 0 | 0 | 1 | 1 | 5 | UNCITED |
| 119 | 0 | 1 | 1 | 0 | 1 | MEDIUM |
| 120 | 2 | 4 | 14 | 2 | 53 | HIGH |
| 120A | 0 | 0 | 4 | 0 | 3 | UNCITED |
| 121 | 6 | 4 | 15 | 4 | 42 | HIGH |
| 122 | 6 | 9 | 14 | 5 | 75 | HIGH |
| 122A | 0 | 1 | 4 | 0 | 4 | MEDIUM |
| 122B | 2 | 1 | 8 | 0 | 7 | MEDIUM |
| 123 | 4 | 5 | 14 | 5 | 33 | HIGH |
| 123A | 5 | 2 | 13 | 0 | 21 | MEDIUM |
| 123B | 5 | 5 | 12 | 0 | 16 | MEDIUM |
| 124 | 5 | 1 | 16 | 0 | 21 | MEDIUM |
| 124A | 1 | 0 | 3 | 0 | 12 | MEDIUM |
| 124C | 2 | 0 | 13 | 0 | 7 | MEDIUM |
| 124E | 7 | 5 | 12 | 0 | 15 | MEDIUM |
| 124F | 4 | 4 | 17 | 2 | 38 | HIGH |
| 124G | 0 | 4 | 5 | 2 | 9 | HIGH |
| 124H | 2 | 5 | 6 | 1 | 9 | HIGH |
| 124I | 0 | 5 | 4 | 2 | 5 | HIGH |
| 124J | 2 | 2 | 3 | 0 | 6 | MEDIUM |
| 124K | 0 | 3 | 4 | 2 | 10 | HIGH |
| 124L | 2 | 4 | 5 | 1 | 8 | HIGH |
| 126 | 0 | 0 | 0 | 0 | 2 | GAP |
| 127 | 4 | 5 | 9 | 2 | 20 | HIGH |
| 128 | 2 | 1 | 5 | 1 | 9 | HIGH |
| 129 | 3 | 3 | 7 | 2 | 7 | HIGH |
| 132 | 4 | 0 | 4 | 0 | 3 | MEDIUM |
| 132A | 1 | 0 | 3 | 0 | 1 | MEDIUM |
| 132a | 0 | 0 | 0 | 0 | 3 | GAP |
| 133 | 6 | 5 | 16 | 2 | 34 | HIGH |
| 134 | 0 | 0 | 4 | 1 | 4 | UNCITED |
| 136 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 138 | 2 | 1 | 4 | 0 | 2 | MEDIUM |
| 139 | 2 | 1 | 9 | 0 | 4 | MEDIUM |
| 140 | 4 | 0 | 6 | 0 | 8 | MEDIUM |
| 143 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 146 | 0 | 0 | 1 | 0 | 1 | UNCITED |
| 147 | 24 | 4 | 26 | 0 | 73 | MEDIUM |
| 147A | 6 | 2 | 22 | 0 | 54 | MEDIUM |
| 147B | 1 | 0 | 3 | 0 | 1 | MEDIUM |
| 150 | 0 | 0 | 2 | 0 | 1 | UNCITED |
| 151 | 1 | 0 | 4 | 0 | 3 | MEDIUM |
| 153 | 10 | 11 | 22 | 11 | 60 | HIGH |
| 154 | 3 | 2 | 7 | 6 | 18 | HIGH |
| 155 | 0 | 0 | 1 | 0 | 5 | UNCITED |
| 156 | 0 | 0 | 0 | 0 | 1 | GAP |
| 157 | 1 | 0 | 2 | 0 | 2 | MEDIUM |
| 158 | 4 | 3 | 7 | 0 | 4 | MEDIUM |
| 159 | 3 | 0 | 6 | 0 | 11 | MEDIUM |
| 160 | 3 | 1 | 7 | 2 | 24 | HIGH |
| 161 | 5 | 6 | 11 | 5 | 58 | HIGH |
| 162 | 2 | 7 | 9 | 1 | 13 | HIGH |
| 163 | 3 | 4 | 6 | 2 | 15 | HIGH |
| 164 | 6 | 1 | 6 | 3 | 9 | HIGH |
| 166 | 3 | 0 | 2 | 0 | 0 | LOW |
| 166A | 0 | 3 | 10 | 0 | 15 | MEDIUM |
| 166C | 2 | 2 | 3 | 1 | 12 | HIGH |
| 166D | 7 | 3 | 8 | 0 | 9 | MEDIUM |
| 169A | 1 | 1 | 5 | 0 | 3 | MEDIUM |
| 169B | 0 | 0 | 0 | 0 | 1 | GAP |
| 172 | 0 | 0 | 2 | 0 | 1 | UNCITED |
| 178 | 2 | 0 | 2 | 0 | 2 | MEDIUM |
| 180 | 0 | 0 | 0 | 0 | 2 | GAP |
| 181 | 0 | 0 | 4 | 0 | 2 | UNCITED |
| 183 | 0 | 0 | 1 | 0 | 2 | UNCITED |
| 191A | 6 | 0 | 16 | 0 | 6 | MEDIUM |
| 193 | 13 | 1 | 14 | 0 | 18 | MEDIUM |
| 194 | 1 | 1 | 2 | 0 | 4 | MEDIUM |
| 195 | 0 | 1 | 1 | 0 | 2 | MEDIUM |
| 197 | 2 | 0 | 2 | 0 | 7 | MEDIUM |
| 198 | 0 | 0 | 1 | 0 | 1 | UNCITED |
| 199 | 1 | 0 | 2 | 0 | 6 | MEDIUM |
| 200 | 0 | 0 | 2 | 0 | 1 | UNCITED |
| 201 | 1 | 0 | 1 | 0 | 6 | MEDIUM |
| 205 | 0 | 0 | 0 | 0 | 1 | GAP |
| 206 | 0 | 0 | 1 | 0 | 2 | UNCITED |
| 207 | 4 | 0 | 4 | 0 | 5 | MEDIUM |
| 211 | 1 | 0 | 1 | 0 | 1 | MEDIUM |
| 213 | 1 | 1 | 6 | 0 | 3 | MEDIUM |
| 215 | 1 | 0 | 1 | 0 | 1 | MEDIUM |
| 216 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 218 | 0 | 0 | 1 | 0 | 1 | UNCITED |
| 219 | 5 | 2 | 6 | 0 | 17 | MEDIUM |
| 220 | 1 | 0 | 2 | 0 | 4 | MEDIUM |
| 222 | 4 | 2 | 5 | 0 | 13 | MEDIUM |
| 223 | 3 | 0 | 8 | 0 | 14 | MEDIUM |
| 224 | 2 | 2 | 5 | 0 | 21 | MEDIUM |
| 226 | 0 | 0 | 1 | 0 | 2 | UNCITED |
| 227 | 0 | 0 | 1 | 0 | 3 | UNCITED |
| 228 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 229 | 1 | 0 | 1 | 0 | 3 | MEDIUM |
| 230 | 7 | 4 | 13 | 0 | 27 | MEDIUM |
| 231 | 0 | 0 | 0 | 0 | 1 | GAP |
| 232 | 0 | 0 | 4 | 0 | 7 | UNCITED |
| 233 | 3 | 0 | 3 | 0 | 4 | MEDIUM |
| 234 | 1 | 0 | 3 | 0 | 3 | MEDIUM |
| 235 | 12 | 1 | 15 | 0 | 41 | MEDIUM |
| 236 | 0 | 0 | 3 | 0 | 10 | UNCITED |
| 237 | 1 | 0 | 2 | 0 | 14 | MEDIUM |
| 238 | 2 | 1 | 5 | 0 | 6 | MEDIUM |
| 239 | 4 | 0 | 4 | 0 | 6 | MEDIUM |
| 261 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 271 | 0 | 0 | 0 | 0 | 1 | GAP |
| 274 | 2 | 4 | 8 | 0 | 8 | MEDIUM |
| 306 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 430 | 0 | 1 | 0 | 0 | 0 | LOW |
| 452 | 0 | 0 | 2 | 0 | 0 | UNCITED |
| 453 | 0 | 0 | 1 | 0 | 0 | UNCITED |
| 456 | 2 | 0 | 4 | 0 | 2 | MEDIUM |
| 501 | 0 | 2 | 0 | 0 | 0 | LOW |

† = watchfire index gap: the article is implemented but its CRR number is absent from watchfire's bundled index, so `@cites` cannot be applied. See the section below.

## Named in source but uncited (UNCITED)

These articles are named in `src/rwa_calc/` production source but carry no `@cites` annotation and no pack value, so no machine-verifiable citation links them. Being named in source is a **weaker implementation signal than `@cites`**: most rows are genuinely implemented code, but a docstring `References:` mention can promote a context-only article here (e.g. a governance requirement the calculator does not compute). Treat a row as implemented only after reading the named modules. They are **not** coverage gaps. Two causes dominate: (1) the SA-CCR / CCR domain (marked †), implemented in `engine/ccr/` but uncitable because watchfire's bundled index omits those CRR articles — each module documents this with a `does not yet contain Art. N` note; (2) a rule that survives from CRR into PS1/26, cited as `PS1/26 Art. N` by the oracle/tests while the packs and code annotate it under `CRR Art. N` — the *Anchored as* column names that citable twin. Rows are ordered by oracle then test weight.

| Article | Src | Oracle | Tests | Watchfire gap | Anchored as |
|---|---|---|---|---|---|
| CRR 228 | 1 | 25 | 3 | — | — |
| PS1/26 118 | 1 | 1 | 5 | — | CRR Art. 118 |
| PS1/26 134 | 4 | 1 | 4 | — | CRR Art. 134 |
| CRR 275 | 8 | 0 | 45 | yes | — |
| CRR 272 | 14 | 0 | 27 | — | — |
| CRR 295 | 3 | 0 | 18 | — | — |
| CRR 62 | 5 | 0 | 13 | — | — |
| CRR 280a | 3 | 0 | 13 | — | — |
| PS1/26 236 | 3 | 0 | 10 | — | CRR Art. 236 |
| CRR 280c | 2 | 0 | 9 | — | — |
| PS1/26 232 | 4 | 0 | 7 | — | CRR Art. 232 |
| CRR 6 | 8 | 0 | 6 | — | — |
| CRR 200 | 4 | 0 | 6 | — | — |
| CRR 280b | 1 | 0 | 6 | — | — |
| PS1/26 155 | 1 | 0 | 5 | — | CRR Art. 155 |
| CRR 34 | 3 | 0 | 3 | — | — |
| PS1/26 120A | 4 | 0 | 3 | — | — |
| CRR 132 | 2 | 0 | 3 | — | PS1/26 para. 132 |
| CRR 191A | 2 | 0 | 3 | — | PS1/26 para. 191A |
| PS1/26 227 | 1 | 0 | 3 | — | CRR Art. 227 |
| CRR 273a | 1 | 0 | 3 | — | — |
| CRR 301 | 2 | 0 | 3 | — | — |
| CRR 439 | 2 | 0 | 3 | — | — |
| PS1/26 181 | 4 | 0 | 2 | — | CRR Art. 181 |
| PS1/26 183 | 1 | 0 | 2 | — | — |
| PS1/26 206 | 1 | 0 | 2 | — | CRR Art. 206 |
| PS1/26 226 | 1 | 0 | 2 | — | CRR Art. 226 |
| CRR 307 | 2 | 0 | 2 | — | — |
| CRR 380 | 2 | 0 | 2 | — | — |
| PS1/26 110 | 2 | 0 | 1 | — | CRR Art. 110 |
| PS1/26 146 | 1 | 0 | 1 | — | — |
| PS1/26 150 | 2 | 0 | 1 | — | CRR Art. 150 |
| CRR 169A | 1 | 0 | 1 | — | PS1/26 para. 169A |
| CRR 172 | 1 | 0 | 1 | — | — |
| PS1/26 172 | 2 | 0 | 1 | — | — |
| CRR 192 | 1 | 0 | 1 | — | — |
| PS1/26 198 | 1 | 0 | 1 | — | CRR Art. 198 |
| PS1/26 200 | 2 | 0 | 1 | — | — |
| PS1/26 218 | 1 | 0 | 1 | — | CRR Art. 218 |
| CRR 221 | 2 | 0 | 1 | — | — |
| CRR 300 | 3 | 0 | 1 | — | — |
| CRR 384 | 3 | 0 | 1 | — | — |
| PS1/26 36 | 1 | 0 | 0 | — | — |
| PS1/26 62 | 2 | 0 | 0 | — | — |
| CRR 99 | 1 | 0 | 0 | — | — |
| PS1/26 136 | 1 | 0 | 0 | — | CRR Art. 136 |
| PS1/26 143 | 1 | 0 | 0 | — | CRR Art. 143 |
| CRR 171 | 1 | 0 | 0 | — | — |
| CRR 180 | 1 | 0 | 0 | — | — |
| CRR 212 | 2 | 0 | 0 | — | — |
| PS1/26 216 | 1 | 0 | 0 | — | — |
| PS1/26 228 | 1 | 0 | 0 | — | — |
| CRR 247 | 1 | 0 | 0 | — | — |
| CRR 259 | 1 | 0 | 0 | — | — |
| PS1/26 261 | 1 | 0 | 0 | — | — |
| CRR 280f | 2 | 0 | 0 | — | — |
| CRR 305 | 2 | 0 | 0 | — | — |
| PS1/26 306 | 1 | 0 | 0 | — | CRR Art. 306 |
| PS1/26 452 | 2 | 0 | 0 | — | CRR Art. 452 |
| PS1/26 453 | 1 | 0 | 0 | — | CRR Art. 453 |
| CRR 497 | 1 | 0 | 0 | — | — |

## Gaps — cited but not implemented

The actionable list: articles referenced **only** by the oracle and/or a (heuristic) test, with no `@cites` annotation, no pack value, and no mention anywhere in production source. Implemented-but-unannotated articles are **not** here — they are in the UNCITED section above. Many rows below are definitional / scope / own-funds articles that a test docstring names in passing and that this calculator does not compute; the *Anchored as* column flags the rare case where the same number is citable under the other instrument. Rows are ordered by oracle then test weight.

| Article | Oracle cases | Test refs | Anchored as |
|---|---|---|---|
| CRR 36 | 0 | 6 | — |
| PS1/26 132a | 0 | 3 | — |
| CRR 48 | 0 | 2 | — |
| PS1/26 126 | 0 | 2 | CRR Art. 126 |
| CRR 132A | 0 | 2 | PS1/26 para. 132A |
| CRR 169 | 0 | 2 | — |
| PS1/26 180 | 0 | 2 | — |
| CRR 268 | 0 | 2 | — |
| CRR 281 | 0 | 2 | — |
| CRR 282 | 0 | 2 | — |
| CRR 1 | 0 | 1 | PS1/26 para. 1 |
| CRR 2 | 0 | 1 | — |
| CRR 132B | 0 | 1 | — |
| CRR 156 | 0 | 1 | — |
| PS1/26 156 | 0 | 1 | — |
| PS1/26 169B | 0 | 1 | — |
| CRR 203 | 0 | 1 | — |
| PS1/26 205 | 0 | 1 | CRR Art. 205 |
| CRR 216 | 0 | 1 | — |
| PS1/26 231 | 0 | 1 | CRR Art. 231 |
| CRR 233A | 0 | 1 | — |
| PS1/26 271 | 0 | 1 | CRR Art. 271 |
| CRR 283 | 0 | 1 | — |

## Generator warnings

Citation strings that could not be parsed into a `(framework, article)` pair and were dropped from the join. Fix the source or extend the parser.

- `PS1/26`
