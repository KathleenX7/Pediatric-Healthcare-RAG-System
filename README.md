# Pediatric Healthcare RAG System

## Abstract

**Healthcare professionals and consultants** rely on clinical guidelines, organizational policies, and government publications that are often distributed across multiple sources and updated as new research emerges, making it difficult to locate relevant information and stay up-to-date with evolving recommendations. This project aims to develop a **retrieval-augmented generation (RAG)** assistant that provides efficient, evidence-based access to current Canadian pediatric healthcare information.

Initially, we will develop a **Web Crawler** to collect **pediatric medical documents** from **authoritative Canadian medical sources**, including the Canadian Paediatric Society, Alberta Health Services, and Health Canada. Using our **Pediatric Healthcare RAG System**, collected documents will be parsed, cleaned, and divided into text chunks before being indexed using BM25 keyword search and embedding-based semantic search, combined through hybrid retrieval. Healthcare professionals and consultants will be able to submit pediatric healthcare questions through a Chat UI, receive evidence-based answers grounded in retrieved information, view supporting citations, and follow links to access the original medical documents. Users will be able to ask follow-up questions about previous responses, allowing them to explore pediatric healthcare topics in greater detail. Users will be able to view source information, including publication dates and issuing organizations, to assess the currency and credibility of retrieved evidence.

Using expert-reviewed **benchmark questions** and **evaluation framework**, the team will assess various metrics related to retrieval accuracy, answer correctness, citation support, and the handling of outdated or insufficient evidence. These evaluations will guide the development of a system that helps healthcare professionals efficiently access reliable, up-to-date information supported by authoritative sources.

## Experiments

The [30-question retrieval benchmark](benchmark30/RUNBOOK.md) groups its inputs, scripts, saved results, and local vector data under `benchmark30/`.
