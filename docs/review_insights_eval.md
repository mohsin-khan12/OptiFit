# Review intelligence: evaluation

50 sample reviews (10 per star rating, drawn at random) were labelled by hand from their title and text, without the star rating: overall sentiment, and the themes the text mentions. Labels: `data/eval/review_labels.csv`. Re-run with `uv run optifit-insights-eval`.

**Caveat:** these are generated sample reviews built from a fixed set of sentences, so the numbers show the pipeline works on this kind of text, not how it would do on real customer reviews. The labeller (Claude, while building the feature) also knew the templates, and the theme examples and keywords were written while looking at the sample sentences, which flatters the theme scores. The sentiment model was not tuned at all.

## Sentiment

Model: `cardiffnlp/twitter-roberta-base-sentiment-latest`.

| | Accuracy | Macro F1 |
|---|---|---|
| RoBERTa model | 78% | 0.64 |
| Word list (fallback) | 76% | 0.63 |
| Always "positive" | 40% | 0.19 |

Confusion matrix of the model (rows = label, columns = prediction):

| | negative | neutral | positive |
|---|---|---|---|
| **negative** | 19 | 1 | 0 |
| **neutral** | 9 | 1 | 0 |
| **positive** | 0 | 1 | 19 |

## Themes

Sentence encoder: `sentence-transformers/all-MiniLM-L6-v2` plus keywords.

| Theme | Precision | Recall | F1 | Labelled mentions |
|---|---|---|---|---|
| comfort | 1.00 | 0.75 | 0.86 | 20 |
| fit | 0.88 | 0.92 | 0.90 | 24 |
| weight | 0.96 | 1.00 | 0.98 | 26 |
| durability | 0.80 | 0.91 | 0.85 | 22 |
| style | 0.97 | 1.00 | 0.98 | 30 |
| value | 1.00 | 1.00 | 1.00 | 24 |
| **all (micro)** | 0.93 | 0.94 | 0.94 | 146 |

## Sentiment mistakes

| Title | Text | Label | Model |
|---|---|---|---|
| Decent but not perfect | The black looked different in the photos. The nose pads dig in a little after a long day. Far too expensive for what you get. The fit was not quite right for my face. Overall fine, just not love. | neutral | negative |
| Returned them | Very light, but they feel a little flimsy in the hand. Sporty look, but they still move a bit during running. The grey shadow looked different in the photos. I like the rectangle shape, but it was not as flattering on me as I hoped. | negative | neutral |
| Decent but not perfect | The nose pads dig in a little after a long day. The satin black looked different in the photos. A bit overpriced. I like the rectangle shape, but it was not as flattering on me as I hoped. Overall fine, just not love. | neutral | negative |
| Decent but not perfect | A bit overpriced. The polished clear looked different in the photos. Overall fine, just not love. | neutral | negative |
| Okay for the price | A bit overpriced. The nose pads dig in a little after a long day. The temples were too long and needed adjusting. Good, but I expected more at this price. | neutral | negative |
| Mixed feelings | The fit was not quite right for my face. A bit heavy on the nose after a few hours. The temples were too long and needed adjusting. Overall fine, just not love. | neutral | negative |
| Fine, not amazing | The polished black fade looked different in the photos. Very light, but they feel a little flimsy in the hand. I like the square shape, but it was not as flattering on me as I hoped. Good, but I expected more at this price. | neutral | negative |
| Okay for the price | The fit was not quite right for my face. They are heavier than I expected and slide down my nose on hot days. Overall fine, just not love. | neutral | negative |
| Mixed feelings | A bit heavy on the nose after a few hours. Too narrow for me, they pinch at the temples. The temples were too long and needed adjusting. Overall fine, just not love. | neutral | negative |
| My new everyday pair |  | positive | neutral |
| Mixed feelings | The temples were too long and needed adjusting. Very light, but they feel a little flimsy in the hand. The matte transparent abyss looked different in the photos. Affordable, but you can tell where they saved money. Overall fine, just not love. | neutral | negative |
