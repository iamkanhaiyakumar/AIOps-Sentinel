# Search in documents
Two small models run inside the application with ONNX Runtime, without PyTorch and without sending anything away. `python -m ai.embedder` and `python -m ai.reranker --download` put them into data/models. `python -m ai.retrieval` measures the search of the application itself (reports/retrieval.json).

## The models
- **all-MiniLM-L6-v2** turns a text of up to 256 tokens into 384 numbers. It is exported from the Hugging Face folder of the computer. The exported file gave the same vectors as the original for all runbooks and several strange texts (largest difference 0.0000002).
- **ms-marco-MiniLM-L6-v2** reads a question together with a passage and judges whether the passage answers it. The script downloads one fixed version of 91 MB and checks its checksum.

Both are published by sentence-transformers under the Apache 2.0 license and were trained mostly on English.

## How a question is answered
1. Keywords (BM25, in the database) and meaning (vectors, in Qdrant) suggest up to 20 passages each.
2. Reciprocal rank fusion joins both lists.
3. The reranker reads the best 12 and puts them in order.
4. The answer consists of up to three sentences, quoted word for word with the number of their passage. No text is generated, so nothing can be invented. A quote can still be the wrong one.

## Does it find the right runbook?
80 questions about the 8 starter runbooks (49 passages). 24 of them have no answer there. The first set (32 with an answer, 12 without) was used to choose the limits below. The second set (24 and 12) checks them.

| Right runbook is first | First set | Second set |
|---|---|---|
| Keywords | 0.88 | 0.83 |
| Meaning | 0.91 | 0.75 |
| Joined | 0.91 | 0.83 |
| Joined and reranked | 0.97 | 0.96 |

After reranking, the right runbook was among the first three for all questions of the first set and for 96% of the second.

## Does it notice that there is no answer?
The reranker alone was too strict: it gave "RAM keeps growing all day" almost no chance, although it put the right passage first. The vectors alone miss some short questions. So a passage counts as an answer if the reranker gives at least 0.01 or the similarity is at least 0.35.

| | First set | Second set |
|---|---|---|
| Quoted the right runbook | 29 of 32 | 23 of 24 |
| Gave no answer where there is none | 12 of 12 | 11 of 12 |

Quoting the right runbook is not yet an answer. Before the measurement, phrases that a correct answer must contain were chosen from the runbooks for every question:

| | First set | Second set |
|---|---|---|
| A quote contains the answer | 25 of 32 | 21 of 24 |
| The first passage contains the answer | 26 of 32 | 21 of 24 |
| Quotes from the right runbook | 40 of 48 | 40 of 47 |

So about one answer in six misses the point, although it is always a true quote. Typical mistakes are a sentence next to the right one, or a symptom instead of a solution. The dashboard therefore shows the whole passages below the quotes. The search was not changed after this measurement.

One question took about 0.5 seconds (median) on the development laptop, most of it for the reranker.

## Limits
- The runbooks and the questions were written together for this project, so the scores are optimistic. Real questions and larger collections will be harder.
- With 24 to 32 questions, one question changes a score by 3 to 4 points.
- The second set was not used to choose the limits, but its results with a stricter limit had been seen before.
- The phrases of the correct answers were chosen by the author of the runbooks, and a good answer in other words does not count.
- [INVESTIGATIONS.md](INVESTIGATIONS.md) evaluates the agents that use this search.
