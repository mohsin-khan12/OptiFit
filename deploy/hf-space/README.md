---
title: OptiFit
emoji: 👓
colorFrom: gray
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
short_description: Discover, compare and match optical frames across brands
---

# OptiFit (Hugging Face Space)

The same Docker image as the main deployment on Render, deployed here by GitHub
Actions on every push to `master` that passes the tests. The Space has more
memory, so it runs the full RoBERTa sentiment model for new reviews.

Space settings (Settings > Variables and secrets):

| Name | Kind | Value |
| --- | --- | --- |
| `OPTIFIT_HF_DATASET` | variable | the dataset with the database and photos, e.g. `you/optifit-data` |
| `OPTIFIT_INSTANCE` | variable | `space` |
| `HF_TOKEN` | secret | a token that can read the dataset and write `reviews/` and `accounts/` |
| `OPTIFIT_SECRET_KEY` | secret | any long random string; signs the login cookies (e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`) |
| `ANTHROPIC_API_KEY` | secret | optional: price check and review summaries |

Source code: https://github.com/mohsin-khan12/OptiFit
