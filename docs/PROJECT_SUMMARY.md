# OptiFit: Discover. Compare. Match.

**Mohsin Khan (200010569)**, MAAI-7102 Software Engineering and Programming, final project report

## Abstract

Buying prescription optical frames has a fragmented discovery problem. Unlike cars, clothing or accessories, users often cannot explore a broad, normalised market catalogue before visiting a retailer. OptiFit is a web application that combines 1,233 optical frames from five brands into a single normalised catalogue. Users can search it in natural language, filter it by fit, compare frames side by side, keep a shortlist, submit structured reviews and check current UAE retail prices. The search extracts filters from the query and ranks the matching frames by semantic and keyword relevance. On 170 labelled queries (150 descriptive, 20 model-number look-ups), OptiFit achieved a precision@5 of 0.56, compared with 0.30 for a keyword baseline, and returned at least one relevant frame in the top five for 75% of queries, compared with 51%. In a fit evaluation with 120 synthetic users, 55% of OptiFit's top-five results had a frame width suited to the user's face, compared with 40% for the baseline. The project has 148 automated tests and runs from a single Docker image.

## 1. Motivation and objectives

### 1.1 Problem

Shoppers can usually compare only the frames stocked by a single retailer. A survey of five UAE retailers found that none carried all 20 brands examined. Brands also describe and measure the same attributes differently, and fit-related details (frame width, weight, nose pads) are difficult to compare across brands.

### 1.2 Users

The target users are people who need vision correction (about one in three people worldwide is myopic) and want a short, well-informed shortlist before visiting a retailer.

### 1.3 Objectives

The objectives were a normalised catalogue with fit attributes; natural-language search that outperforms keyword search; browsing, filtering, comparison, up to five saved favourites and structured feedback; and reliable software supported by automated tests. Optional extensions were user logins, review analysis, price comparison and frame-shape comparison. OptiFit is a decision-support tool; it is neither an online shop nor a medical fitting tool.

## 2. Architecture and implementation

### 2.1 Overview

A React front end communicates with a single FastAPI server, which enforces authentication and serves the API. Four modules (search, fit and comparison, reviews and prices, accounts) share one SQLite database built offline from the brand data, and each module can be modified and tested independently. Figure 1 in Appendix A shows the full architecture.

### 2.2 Search pipeline

A query such as "lightweight round titanium frames for women under $400" is processed in three stages.

**(a) Filter extraction.** A rule-based parser extracts structured filters (round, titanium, women, under $400, lightweight).

**(b) Ranking.** Frames that satisfy the filters are scored by combining the semantic similarity of their description to the query (using the MiniLM sentence-embedding model), the similarity of their best-matching review, and a BM25 keyword score. An exact model number such as "OX8156" is always ranked first.

**(c) Explanation.** Each result displays a **% match** (60% from the requested attributes it satisfies and 40% from text relevance), and missing attributes are shown on hover. If no frame satisfies all filters, the least important filter is relaxed.

### 2.3 Main technologies

The server uses Python with **FastAPI**; storage uses **SQLite** with **sqlite-vec** for vector search and **FTS5** for keyword search; embeddings come from **MiniLM** (sentence-transformers), which runs efficiently on a laptop CPU; the front end uses **React**; and **Docker** and **GitHub Actions** handle building and testing. This keeps the application in one process and one database file, so it runs simply in any environment.

### 2.4 Additional features

Additional features include catalogue filters (fit, weight, nose pads, activity, size in mm); **comparison** of up to five frames, with their front outlines overlaid at true scale; **review analysis** (sentiment and topics mentioned); a **price check** across three UAE retailers using Claude with web search; and **user login** with securely hashed passwords.

## 3. Testing, evaluation and results

### 3.1 Automated tests

The project has **148 automated tests, all passing**. They cover data cleaning, query parsing, the search engine, every API route, authentication, the price check and the evaluation code. Ten **browser tests** (Playwright) exercise the main user journeys: login, search, filtering, reviewing, saving, comparison and price checking. GitHub Actions runs the full suite inside the Docker image on every push.

### 3.2 Search evaluation

The evaluation set contains **170 labelled queries**: **150 descriptive queries** and **20 model-number look-ups**. Each descriptive query was generated from a real frame's attributes in one of four styles: plain attribute terms ("need Oakley grey optical frames"), vocabulary unknown to the parser ("jet boxy glasses"), fit requirements, or longer conversational sentences. A frame is relevant when it satisfies every attribute in the query; this rule was applied to all 1,233 frames. Two descriptive queries have fewer than five relevant models in the catalogue, so precision is reported on the remaining **148**.

**Precision@5 (P@5)** is the proportion of relevant frames among the top five results (three relevant out of five gives 0.6). **Hit@5** is the proportion of queries with at least one relevant frame in the top five.

### 3.3 Search results

OptiFit significantly outperforms the keyword baseline (p < 0.001; brackets show 95% confidence intervals).

| Measure | OptiFit | Keyword search (baseline) |
|---|---|---|
| P@5 (148 queries) | **0.56** [0.50-0.62] | 0.30 [0.25-0.36] |
| Hit@5 (148 queries; proposal target 80%) | **75%** | 51% |
| Model number found first (20 look-ups) | 20 / 20 | 18 / 20 |

### 3.4 Manual validation of the labels

Because the queries and labels were generated automatically, a sample was validated by hand. For 16 queries (four per style), the top five results of both systems were pooled, shuffled and judged blind: 146 of the 154 results could be judged (8 were sold out or had broken links). The manual labels agreed with the automatic labels in **76.7% of cases (Cohen's kappa 0.49, moderate agreement)**, rising to **80.8% (kappa 0.58)** after three rule errors were corrected, including the handling of sale prices. Under the manual labels, OptiFit's P@5 on these queries was **0.36, compared with 0.31** for the baseline: still ahead, but by a smaller margin, mainly because of appearance-based queries. Appendix B lists these 16 queries and further examples.

### 3.5 Fit evaluation

**(a) Validity of the fit labels.** The width-based fit labels were compared with the brands' own fit labels for 769 frames. Agreement was no better than chance (kappa 0.02): frames that brands describe as "narrow" are, on average, as wide as those described as "regular". The fit attribute therefore currently combines two different definitions.

**(b) Fit of the top results.** For 120 synthetic users with a narrow, medium or wide face, **55% of OptiFit's top-five results had a suitable physical width, compared with 40% for the baseline and 33% for random selection.** They also met the users' other requirements in 74% of cases. OptiFit performed considerably better for wide faces (64% against 26%) but slightly worse for narrow faces (51% against 59%), which is consistent with finding (a).

### 3.6 Proposal success criteria

Catalogue completeness: met and exceeded. Search outperforms keyword search: met. A relevant frame in the top five for 80% of queries: partially met (75%, on a substantially harder test). Core user journey: met, verified by the browser tests.

## 4. Deliverables, setup and use

### 4.1 Repository

https://github.com/mohsin-khan12/OptiFit, submitted commit `4d9930dedfc`. Live site: https://optifit-13ho.onrender.com (log in as `demo` / `demo`; the free server sleeps when idle and takes about 3 minutes to start). The repository contains the code (`src/optifit`, `frontend`), tests, evaluation data and results (`data/eval`), and the Docker and CI configuration. The README documents every command, the tested environment (Windows and Linux; Python 3.12; laptop CPU, no GPU) and how to obtain the data from Hugging Face. The only paid service is an optional Claude API key, used for the price check and review summaries.

### 4.2 Setup

Run `uv sync` and obtain the data as described in the README, build the front end (`cd frontend && npm install && npm run build`), then run `uv run optifit` and open http://127.0.0.1:8000 (log in as `demo` / `demo`). Tests: `uv run pytest`. Evaluations: `uv run optifit-search-eval` and `uv run optifit-fit-eval`.

### 4.3 Main workflow

The user logs in, searches in natural language or filters by fit and size, opens a frame, saves up to five frames, compares them side by side and checks their UAE prices.

## 5. Conclusion

OptiFit delivers all proposed core features and most optional extensions, supported by 148 automated tests and an online deployment. On a substantially larger evaluation than originally planned, as recommended in the intermediate feedback, the search places nearly twice as many relevant frames in the top five as keyword search (0.56 against 0.30), and it shifts results towards frames that suit the user's face width.

The main limitations are unfamiliar vocabulary, appearance-based queries and inconsistent fit labels. Future work includes extracting filters with a language model and matching frame width to a measured face width.

### Proposed vs delivered

| Proposed | Delivered | Status |
|----------------------------------------|----------------------------------------------|------------|
| 100 frames, 4 brands, fit details | 1,233 frames (707 models), 5 brands, fit details | Exceeded |
| Semantic search plus filters | Parsed filters, hybrid ranking, % match | Done |
| 15-20 test queries, P@5 vs baseline | 170 queries, P@5 0.56 vs 0.30, manual check | Exceeded |
| Relevant frame in top five for 80% | 75%, on a much harder test | Partially met |
| Fit filters; frame comparison | Fit, weight, nose-pad, size filters; compare five | Done |
| Five favourites; structured feedback | Five favourites; stars, comfort, sport, age effect | Done |
| Data, API and end-to-end tests | 148 tests incl. 10 browser tests, in CI | Done |
| Runs locally from instructions | Local, Docker, and live on Render | Exceeded |
| Five optional extensions | All except photo voting | 4 of 5 |

## Appendix A. Architecture

![Figure 1. Architecture: features and technology (top), GitHub and CI/CD (middle), hosting and outside services (bottom).](architecture.png)

## Appendix B. Test queries and results

**B.1 The 16 manually checked queries**, scored by hand and with the automatic labels.

| Query | Style | OptiFit | Keyword search | OptiFit | Keyword search |
|--------------------------------------------------|------------|-----------|-----------|-----------|-----------|
| looking for geometric specs below $150 | Plain | 0.2 | 0.0 | - | - |
| Ray-Ban square eyeglasses under $200 | Plain | 0.2 | 0.0 | 0.4 | 0.0 |
| I want Ray-Ban optical frames under $250 | Plain | 0.6 | 0.0 | 0.8 | 0.0 |
| I want Tom Ford acetate specs under $500 | Plain | 1.0 | 0.4 | 1.0 | 0.4 |
| looking for injection-moulded specs, so light I forget I'm wearing them | New words | 0.0 | 0.6 | 0.0 | 0.0 |
| show me masculine polymer glasses | New words | 0.6 | 0.8 | 0.8 | 1.0 |
| I want brass-toned metallic specs | New words | 0.2 | 0.6 | 0.2 | 0.4 |
| masculine injection-moulded specs | New words | 0.8 | 0.2 | 0.8 | 0.4 |
| need men's frames, adjustable nose pads | Fit | 1.0 | 1.0 | 1.0 | 1.0 |
| I want slim horizontal specs, medium fit | Fit | 0.2 | 0.0 | 0.2 | 0.0 |
| looking for specs for a narrow face | Fit | 0.6 | 0.6 | 1.0 | 1.0 |
| I want angular chunky frames for an average face | Fit | 0.0 | 0.2 | 0.0 | 0.0 |
| Can you find me lightweight ebony polymer eyeglasses | Sentence | 0.4 | 0.0 | 0.4 | 0.0 |
| My optician said I should get lightweight frames for men for running | Sentence | 0.0 | 0.6 | 0.6 | 0.0 |
| Looking for high-end eyeglasses for women for an average face | Sentence | 0.0 | 0.0 | 0.0 | 0.0 |
| Can you find me lightweight khaki specs below $200 | Sentence | 0.0 | 0.0 | 0.2 | 0.0 |
| **Average** | | **0.36** | **0.31** | **0.46** | **0.26** |

*Score = share of the top five results that were relevant (1.0 = all five). A dash: no frame fully matches. New words: terms the query parser does not know.*

**B.2 Example queries from the full set of 170**, scored with the automatic labels.

| Query | Style | OptiFit | Keyword search |
|----------------------------------------------------------------------|------------|-----------|-----------|
| black acetate glasses under $500 | Plain | 1.0 | 0.0 |
| need blue glasses below $200 | Plain | 0.4 | 0.4 |
| metal aviator glasses | Plain | 0.8 | 1.0 |
| need hand-polished glasses for office screen time | New words | 0.8 | 0.0 |
| looking for jet boxy glasses | New words | 0.0 | 0.4 |
| luxury Top Gun style glasses | New words | 0.0 | 0.0 |
| optical frames for a broad face | Fit | 1.0 | 0.0 |
| rectangular optical frames, my temples are close together | Fit | 0.4 | 0.2 |
| boxy optical frames for a wide face | Fit | 0.6 | 1.0 |
| Can you find me plastic oval glasses less than $250 | Sentence | 1.0 | 0.2 |
| My optician said I should get boxy eyeglasses less than $600 for my dad for an average face | Sentence | 0.2 | 0.4 |
| I'm after some luxury black Lennon-style eyeglasses | Sentence | 0.0 | 0.0 |
| rx6414 | Model no. | rank 1 | rank 1 |
| Oakley Pitchman R | Model no. | rank 1 | rank 2 |
| Ray-Ban Ray-ban Meta (gen 3) Wayfarer Optics | Model no. | rank 1 | rank 4 |

*Score = share of the top five results that were relevant; for look-ups, the rank of the requested frame.*
