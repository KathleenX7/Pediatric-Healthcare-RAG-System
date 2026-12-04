"""Run one shared BM25 baseline and dense and hybrid search for four encoders."""

import argparse

from embed_chunks_1 import MODELS, read_chunks
from evaluate_retrieval_4 import add_evaluation_args, read_judgments, run_experiment, write_csv
from retrieve_chunks_3 import Retriever, open_database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_evaluation_args(parser)
    args = parser.parse_args()
    client = None
    try:
        chunks = read_chunks(args.chunks)
        questions, judgments = read_judgments(args.questions, chunks)
        client = open_database(args.db_path)
        retriever = Retriever(chunks, client, args.device)
        for model in MODELS:
            retriever.verify_collection(model)
        experiments = [(None, "bm25")] + [(model, method) for model in MODELS for method in ("dense", "hybrid")]
        rows = [run_experiment(retriever, questions, judgments, model, method, args.output_dir)
                for model, method in experiments]
        path = args.output_dir / "experiment_metrics.csv"
        write_csv(path, rows[0].keys(), rows)
        print(f"Wrote {path}")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    main()
