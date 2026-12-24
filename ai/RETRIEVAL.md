# Search in documents
`python -m ai.embedder` turns the sentence model all-MiniLM-L6-v2 into data/models/embedder for the application, and `python -m ai.retrieval` measures the search (reports/retrieval.json).

## The model
It turns a text of up to 256 tokens into 384 numbers. The application runs it with ONNX Runtime instead of PyTorch. Both gave the same vectors for all runbooks and several strange texts (largest difference 0.0000002). The model must already be in the Hugging Face folder of the computer; the script downloads nothing. It is published by sentence-transformers under the Apache 2.0 license and was trained mostly on English.

## Does it find the right runbook?
32 questions, each belonging to one of the 8 starter runbooks (48 passages). The table shows how often a passage of the right runbook was among the first results:

| | First | First 3 | First 5 |
|---|---|---|---|
| Search by meaning | 0.91 | 1.00 | 1.00 |
| Keywords (BM25) | 0.78 | 0.91 | 0.91 |

Search by meaning finds "RAM keeps growing all day" in the runbook about memory, although they share hardly a word. Keywords were better for "Queries take ages". One question takes about 4 ms to embed on the development laptop.

## Limits
- The runbooks and the questions were written together for this project, so the scores are optimistic. Real questions and larger collections will be harder.
- With 32 questions, one question changes a score by 3 points.
- Only the runbook is judged, not whether the passage answers the question.
- The nearest passages are always returned, even if nothing fits. The similarity is shown so that users can judge.
- Hybrid search, reranking and answers with citations are task 31.
