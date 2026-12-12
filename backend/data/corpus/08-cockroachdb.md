---
title: CockroachDB
---
# CockroachDB

**CockroachDB** is a distributed SQL database developed by **Cockroach Labs**, a company founded in 2015 by **Spencer Kimball**, **Peter Mattis** and **Ben Darnell**. Its architecture was inspired by **Google Spanner**, and it speaks the **PostgreSQL** wire protocol.

## Ranges and Raft

CockroachDB splits its key space into ranges. Each range is replicated, by default three times, and every range runs its own **Raft** group to agree on writes. A leaseholder replica serves reads for its range.

## Clocks without atomic hardware

Spanner relies on TrueTime, which needs GPS receivers and atomic clocks. CockroachDB is designed to run on commodity hardware, so it uses **hybrid logical clocks** (HLC) instead, together with a configured maximum clock offset. If a node's clock drifts beyond that offset, the node shuts itself down rather than risk serving inconsistent data.

## Isolation

CockroachDB runs transactions at **serializable** isolation by default.
