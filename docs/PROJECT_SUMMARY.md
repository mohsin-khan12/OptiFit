# OptiFit: Discover. Compare. Match.

**Mohsin Khan (200010569)**, MAAI-7102 Software Engineering and Programming, final project report

## Abstract

Buying prescription optical frames has a fragmented discovery problem. Unlike cars, clothing or accessories, users often cannot explore a broad, normalised market catalogue before visiting a retailer. OptiFit is a web app that puts 1,233 optical frames from five brands into one clean catalogue. Users can search it in plain English, filter it by fit, compare frames side by side, save a shortlist, write reviews and check UAE shop prices. The search reads filters from the question (shape, price, face size and so on) and ranks frames by meaning as well as by keywords. I tested it on 170 labelled questions (150 descriptive questions and 20 model-number look-ups). In the first five results, 56% of the frames were correct, against 30% for a plain keyword search. At least one correct frame appeared in the top five for 75% of questions, against 51% for keyword search. Fit was tested as well: for 120 made-up users, 55% of OptiFit's top five had the right width for the face, against 40% for keyword search. The project has 148 automated tests and runs locally or online from one Docker image.

## 1. Motivation and objectives

### 1.1 Problem

A shopper can only compare the frames that one shop happens to stock. In a survey of five UAE shops, no shop carried all 20 brands I looked for. Brands also use different names and measurements for the same things, and fit details (frame width, weight, nose pads) are hard to compare.

### 1.2 Users

Anyone who needs glasses (about one in three people worldwide is short-sighted) and wants a short, well-informed list before visiting a shop.

### 1.3 Objectives

A clean catalogue with fit details; natural-language search that beats keyword search; browse, filter, compare, save up to five favourites and leave structured feedback; and reliable software with automated tests. Optional extras: logins, review analysis, price comparison and frame-shape comparison. OptiFit is a decision-support tool, not a shop and not a medical fitting tool.

## 2. Architecture and implementation

### 2.1 Overview

React pages talk to one FastAPI server, which checks the login and serves the API. Four modules (search, fit and compare, reviews and prices, accounts) share one SQLite file built offline from the brand data, and each can be changed and tested on its own. Figure 1 in Appendix A shows the full architecture.

### 2.2 How search works

A question such as "lightweight round titanium frames for women under $400" is handled in three steps.

**(a) Read the filters.** A rule-based parser picks out filters (round, titanium, women, under $400, lightweight).

**(b) Score the frames that pass.** The score mixes how close its description is in *meaning* to the question (a small language model, MiniLM, turns text into numbers), how close its best review is, and a classic *keyword* score (BM25). An exact model number such as "OX8156" always goes first.

**(c) Explain the result.** Each result shows a **% match** (60% from the asked-for details it has, 40% from text closeness; hover to see what is missing). If nothing passes, the least important filter is relaxed.

### 2.3 Main technologies and why

Python with **FastAPI** for the server; **SQLite** with **sqlite-vec** (meaning search) and **FTS5** (keyword search); **MiniLM** from sentence-transformers, small enough for a laptop CPU; **React** for the pages; **Docker** and **GitHub Actions** for building and testing. I chose these to keep everything in one process and one file, so the app is easy to run anywhere.

### 2.4 Other features

Catalogue filters (fit, weight, nose pads, activity, size in mm); **compare** up to five frames, with their front outlines overlaid at true size; **review analysis** (positive or negative, and which topics are mentioned); a **price check** at three UAE shops using Claude with web search; and **login** with securely stored passwords.

## 3. Testing, evaluation and results

### 3.1 Automated tests

There are **148 automated tests, all passing**. They cover data cleaning, query parsing, the search engine, every API route, logins, the price check and the evaluation code. Ten **browser tests** (Playwright) click through the main journeys: log in, search, filter, review, save, compare and price check. GitHub Actions runs them all in the Docker image on every push.

### 3.2 Search evaluation

I wrote **170 test questions** and marked which frames are correct for each one: **150 descriptive questions** and **20 model-number look-ups**. Each descriptive question was built from a real frame's facts and worded in one of four ways: plain words ("need Oakley grey optical frames"), words the parser does not know ("jet boxy glasses"), fit needs or long sentences. A frame counts as correct when it has every fact the question asks for (shape, price, colour...), checked for all 1,233 frames. Two descriptive questions have fewer than five correct models in the whole catalogue, so precision is reported on the other **148**.

**Precision@5 (P@5)** is the share of the first five results that are correct (3 correct out of 5 gives 0.6). **Hit@5** is the share of questions with at least one correct frame in the top five.

### 3.3 Search results

OptiFit clearly beats keyword search (p < 0.001; brackets are 95% confidence intervals).

| Measure | OptiFit | Keyword search (baseline) |
|---|---|---|
| P@5 (148 questions) | **0.56** [0.50-0.62] | 0.30 [0.25-0.36] |
| Hit@5 (148 questions; proposal target 80%) | **75%** | 51% |
| Model number found first (20 look-ups) | 20 / 20 | 18 / 20 |

### 3.4 Manual check of the labels

The test questions and their labels were generated automatically, so I checked them by hand. For 16 questions (4 of each type), the top five results of OptiFit and of keyword search were shuffled together, and I marked each of the 154 results correct or not without knowing which system found it. 146 could be judged (8 were sold out or had dead links). My labels agreed with the automatic ones **76.7% of the time (Cohen's kappa 0.49, moderate)**, and **80.8% (kappa 0.58)** after fixing three rule mistakes, such as judging sale prices. With my own labels, OptiFit's P@5 on these 16 questions was **0.36 against 0.31** for keyword search: still ahead, but by less, mainly on questions about looks. Appendix B lists all 16 questions with both systems' scores, plus examples from each type of the 170.

### 3.5 Fit evaluation

**(a) Are the fit labels right?** I checked them against the brands' own labels for 769 frames. My width rule agrees with the brands no better than chance (kappa 0.02): frames the brand calls "narrow" are, on average, just as wide as "regular" ones. So "fit" currently mixes two meanings.

**(b) Do the top results fit the user?** For 120 made-up users with a narrow, medium or wide face, **55% of OptiFit's top five had the right physical width, against 40% for keyword search and 33% by chance.** Results also met the user's other wishes 74% of the time. OptiFit was much better for wide faces (64% against 26%) but slightly worse for narrow faces (51% against 59%), which matches (a).

### 3.6 Proposal success criteria

Catalogue: met and exceeded. Search beats keyword search: met. A correct frame in the top five for 80% of questions: not met (75%, on a much harder test). Core journey works: met, covered by the browser tests.

## 4. Deliverables, setup and use

### 4.1 Repository

https://github.com/mohsin-khan12/OptiFit, submitted commit `4d9930dedfc`. Live site: https://optifit-13ho.onrender.com (log in as `demo` / `demo`; the free server sleeps when unused and takes about 3 minutes to wake up). It holds the code (`src/optifit`, `frontend`), tests, evaluation data and results (`data/eval`), Docker and CI files. The README lists every command, the tested setup (Windows and Linux in Docker, Python 3.12, an ordinary laptop CPU, no GPU needed) and how to get the data and models from Hugging Face. The only paid service is an optional Claude API key (price check, review summaries).

### 4.2 Setup

`uv sync`, `uv run optifit-prepare`, build the pages (`cd frontend && npm install && npm run build`), then `uv run optifit` and open http://127.0.0.1:8000 (log in as `demo` / `demo`). Tests: `uv run pytest`. Evaluations: `uv run optifit-search-eval` and `uv run optifit-fit-eval`.

### 4.3 Main workflow

Log in, search in plain words or filter by fit and size, open a frame, save up to five, compare them side by side and check their UAE prices.

## 5. Conclusion

OptiFit delivers the proposal and most optional extras: a 1,233-frame cross-brand catalogue, natural-language search, fit filters, comparison, reviews, logins, price checks and an online deployment, covered by 148 automated tests. On a much larger evaluation, as the professor asked, the search gets nearly twice as many correct frames into the top five as keyword search (0.56 against 0.30), and it moves results towards frames that fit the user's face.

Weak spots: unfamiliar wording, requests about looks and mixed fit labels. Next: read filters with a language model and match frame width to a measured face width.

### Proposed vs delivered

| Proposed | Delivered | Status |
|----------------------------------------|----------------------------------------------|------------|
| 100 frames from 4 brands, with fit details | 1,233 frames (707 models) from 5 brands, with fit details | Exceeded |
| Natural-language search with embeddings, plus filters | Filters read from the question, meaning and keyword search, % match | Done |
| Search test: 15-20 questions, P@5 vs keyword search | 170 questions, P@5 0.56 vs 0.30, 16 checked by hand | Exceeded |
| A correct frame in the top five for 80% of questions | 75%, on a much harder test | Not met |
| Filter by fit; compare frame details | Fit, weight, nose pad and size filters; compare up to five | Done |
| Save up to five; structured feedback | Up to five saved; stars, comfort, sports use, age effect | Done |
| Data, API and end-to-end tests | 148 tests incl. 10 browser tests, run by CI | Done |
| Runs locally from the instructions | Runs locally, in Docker and live on Render | Exceeded |
| Optional: review analysis, logins, prices, shape comparison, photo voting | All but photo voting | 4 of 5 |

## Appendix A. Architecture

![Figure 1. Architecture: features and technology (top), GitHub and CI/CD (middle), hosting and outside services (bottom).](architecture.png)

## Appendix B. Test questions and results

Types: Plain words, New words (words the parser does not know), Fit, Sentence (long sentences) and Model no. (model-number look-ups).

**B.1 The 16 hand-checked questions.** P@5 of each system, using my hand labels and the automatic labels. A dash means no frame in the catalogue fully matches, so the question is left out of the main results (it counts as 0 in the averages).

| Question | Type | OptiFit (hand) | Keyword (hand) | OptiFit (auto) | Keyword (auto) |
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

**B.2 Examples from the 170 questions** (automatic labels). For model-number look-ups the table shows the rank of the asked-for frame.

| Question | Type | OptiFit | Keyword |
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
