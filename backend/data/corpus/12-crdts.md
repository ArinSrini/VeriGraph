---
title: Conflict-free replicated data types
---
# Conflict-free replicated data types

**Conflict-free replicated data types** (CRDTs) were formalised by **Marc Shapiro**, **Nuno Preguiça**, **Carlos Baquero** and **Marek Zawirski** in 2011. A CRDT lets replicas accept updates independently, without coordination, and still converge to the same state once they have seen the same updates.

## Two families

State-based CRDTs ship their whole state and merge it with a join that is commutative, associative and idempotent. Operation-based CRDTs ship operations and require a delivery layer that delivers each operation exactly once in causal order.

## Examples

A **G-Counter** only grows; a **PN-Counter** pairs two G-Counters to support decrements; an **OR-Set** (observed-remove set) lets an element be added again after it was removed. CRDTs give strong eventual consistency without consensus, which is the opposite trade-off from Raft and Paxos: always available for writes, but with no single agreed order of operations.
