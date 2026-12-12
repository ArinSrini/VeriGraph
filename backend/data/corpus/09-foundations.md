---
title: Foundations of distributed consensus
---
# Foundations of distributed consensus

## The FLP result

In 1985 **Michael Fischer**, **Nancy Lynch** and **Michael Paterson** proved that no deterministic algorithm can guarantee consensus in a fully asynchronous system if even one process may crash. This result, known as **FLP impossibility**, is why practical protocols such as Paxos and Raft rely on timeouts: they guarantee safety always and make progress only when the network behaves well enough.

## The CAP theorem

**Eric Brewer** presented the CAP conjecture in 2000: a distributed data store cannot provide consistency, availability and partition tolerance all at once. **Seth Gilbert** and **Nancy Lynch** proved it as a theorem in 2002. During a network partition a system must choose between consistency and availability.

## Quorums and failure models

To tolerate f crash failures, a majority-quorum protocol needs 2f + 1 replicas. Tolerating f Byzantine failures, where nodes may lie, needs 3f + 1 replicas. **Practical Byzantine Fault Tolerance** (PBFT), published by **Miguel Castro** and **Barbara Liskov** in 1999, showed that Byzantine agreement can be fast enough for real services.
