# ADR 0002 — Fuse dense, BM25 and graph traversal with RRF

**Status:** accepted · 2026-12-13

## Context
Multi-hop questions mention the first entity of a chain but not the bridge ("the datastore behind
Kubernetes" never says *etcd*). Dense retrieval finds the first hop; it rarely finds the second.

## Decision
Three channels per sub-query: dense (bge-small or hashing), BM25, and a 2-hop walk from linked
entities that scores chunks by the entities they mention (closer hops weigh more; chunks naming two
seeds get a bridge bonus). Fuse with Reciprocal Rank Fusion (k = 60), which needs no score
calibration across channels. Dependent sub-queries start from entities found by their parents.

## Consequences
Graph-RAG raises fact recall from 0.88 to 0.93 on the golden set with negligible latency. The walk
returns the edges it used, which the UI lights as the route.
