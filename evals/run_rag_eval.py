import argparse
import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.base import Base
from app.database.models import DocumentChunk
from app.rag.embeddings import EmbeddingService
from app.rag.retrieval import RetrievalService
from app.rag.vector_store import InMemoryVectorStore
from app.services.chat_service import ChatService
from app.services.llm_service import LLMService

DATASET_PATH = Path(__file__).parent / "data" / "company_policy.json"


class FixedRetrieval:
    def __init__(
        self,
        results: list[Any],
        retrieval_service: RetrievalService,
    ) -> None:
        self.results = results
        self.retrieval_service = retrieval_service

    async def retrieve(self, query: str) -> list[Any]:
        return self.results

    def citations(self, results: list[Any]) -> list[dict[str, object]]:
        return self.retrieval_service.citations(results)


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


async def evaluate(*, k: int, live_llm: bool) -> dict[str, object]:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    settings = Settings(
        mock_llm=not live_llm,
        rag_top_k=k,
        rag_similarity_threshold=0.25,
    )
    settings.validate_runtime_configuration()
    embeddings = EmbeddingService(settings)
    vector_store = InMemoryVectorStore()
    passages = dataset["passages"]
    passage_by_id = {passage["id"]: passage for passage in passages}

    for passage in passages:
        chunk = DocumentChunk(
            document_id=uuid5(NAMESPACE_URL, f"policy-eval:{passage['id']}"),
            chunk_id=passage["id"],
            document_name=passage["document"],
            source=passage["document"],
            page_number=1,
            access_scope="employee",
            content=passage["text"],
        )
        vector_store.add(chunk, await embeddings.embed_text(passage["text"]))

    retrieval_service = RetrievalService(embeddings, vector_store, settings)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    llm_service = LLMService(settings)
    case_results: list[dict[str, object]] = []
    recall_values: list[float] = []
    precision_values: list[float] = []
    answer_fact_values: list[float] = []
    evidence_coverage_values: list[float] = []
    grounded_claim_count = 0
    supported_claim_count = 0
    citation_true_positives = 0
    citation_count = 0
    relevant_count = 0
    abstention_correct = 0
    unanswerable_count = 0
    answerability_correct = 0

    try:
        for case in dataset["cases"]:
            retrieved = await retrieval_service.retrieve(case["question"])
            retrieved_ids = [result.chunk.chunk_id for result in retrieved]
            relevant_ids = set(case["relevant_passage_ids"])
            denominator = min(k, len(passages))
            hits = len(set(retrieved_ids) & relevant_ids)
            precision = hits / denominator
            precision_values.append(precision)
            if relevant_ids:
                recall_values.append(hits / len(relevant_ids))
                relevant_count += len(relevant_ids)

            static_retrieval = FixedRetrieval(retrieved, retrieval_service)
            with Session(engine, expire_on_commit=False) as session:
                chat_result = await ChatService(
                    session=session,
                    llm_service=llm_service,
                    retrieval_service=static_retrieval,
                    settings=settings,
                ).chat(case["question"], None)

            citation_ids = [str(source["chunk_id"]) for source in chat_result.sources]
            citation_true_positives += len(set(citation_ids) & relevant_ids)
            citation_count += len(citation_ids)
            expected_facts = case["expected_facts"]
            answer_lower = chat_result.answer.casefold()
            evidence_text = " ".join(
                passage_by_id[passage_id]["text"]
                for passage_id in retrieved_ids
                if passage_id in passage_by_id
            ).casefold()
            matched_answer_facts = [
                fact for fact in expected_facts if fact.casefold() in answer_lower
            ]
            grounded_claim_count += len(matched_answer_facts)
            supported_claim_count += sum(
                fact.casefold() in evidence_text for fact in matched_answer_facts
            )
            answer_fact_values.extend(
                [float(fact in matched_answer_facts) for fact in expected_facts]
            )
            evidence_coverage_values.extend(
                [float(fact.casefold() in evidence_text) for fact in expected_facts]
            )
            abstained = chat_result.answer.startswith(
                "I could not find sufficient information"
            )
            is_answerable = case["answerable"]
            answerability_correct += int(abstained != is_answerable)
            if not is_answerable:
                unanswerable_count += 1
                abstention_correct += int(abstained and not chat_result.sources)

            case_results.append(
                {
                    "id": case["id"],
                    "retrieved_passage_ids": retrieved_ids,
                    "relevant_passage_ids": sorted(relevant_ids),
                    "recall_at_k": (
                        round(hits / len(relevant_ids), 4) if relevant_ids else None
                    ),
                    "precision_at_k": round(precision, 4),
                    "answerable": is_answerable,
                    "abstained": abstained,
                    "exact_expected_fact_recall": _ratio(
                        len(matched_answer_facts),
                        len(expected_facts),
                    ),
                    "expected_fact_evidence_coverage": _ratio(
                        sum(
                            fact.casefold() in evidence_text for fact in expected_facts
                        ),
                        len(expected_facts),
                    ),
                    "citation_passage_ids": citation_ids,
                    "answer": chat_result.answer,
                }
            )
    finally:
        engine.dispose()

    def average(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 4) if values else None

    return {
        "dataset": dataset["name"],
        "mode": "live_llm" if live_llm else "mock_llm",
        "k": k,
        "metrics": {
            "recall_at_k_answerable_queries": average(recall_values),
            "precision_at_k_all_queries": average(precision_values),
            "citation_precision": _ratio(citation_true_positives, citation_count),
            "citation_recall": _ratio(citation_true_positives, relevant_count),
            "exact_expected_fact_recall": average(answer_fact_values),
            "expected_fact_evidence_coverage": average(evidence_coverage_values),
            "groundedness_of_matched_expected_facts": _ratio(
                supported_claim_count,
                grounded_claim_count,
            ),
            "unanswerable_abstention_accuracy": _ratio(
                abstention_correct,
                unanswerable_count,
            ),
            "answerability_accuracy": _ratio(
                answerability_correct,
                len(case_results),
            ),
        },
        "cases": case_results,
        "interpretation": (
            "Exact phrase matching is a conservative offline proxy, not a semantic "
            "LLM judge. Mock-mode answer metrics do not represent production answer "
            "quality."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the synthetic policy RAG eval.")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument(
        "--live-llm",
        action="store_true",
        help="Use configured OpenAI embeddings and chat completions.",
    )
    args = parser.parse_args()
    if args.k <= 0:
        parser.error("--k must be a positive integer")
    results = asyncio.run(evaluate(k=args.k, live_llm=args.live_llm))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
