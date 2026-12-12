---
title: Raft consensus algorithm
---
# Raft consensus algorithm

**Raft** is a consensus algorithm for managing a replicated log. It was designed by **Diego Ongaro** and **John Ousterhout** at **Stanford University** and described in the paper "In Search of an Understandable Consensus Algorithm", which won a Best Paper Award at **USENIX ATC** in 2014. The authors set understandability as the primary design goal, because they found **Paxos** hard to teach and hard to implement correctly.

## How Raft decomposes consensus

Raft separates consensus into three subproblems: leader election, log replication and safety. At any time each server is a leader, a follower or a candidate. Time is divided into terms, and each term begins with an election. A server that hears nothing from a leader before its randomized election timeout expires becomes a candidate and requests votes. Randomized timeouts make split votes rare, and the paper suggests timeouts in the range of 150 to 300 milliseconds.

## Log replication and quorums

The leader accepts client commands, appends them to its log and replicates them to followers. An entry is committed once a majority of servers has stored it. Because every decision needs a majority, a Raft cluster of five servers tolerates the failure of two servers, and a cluster of three servers tolerates one failure. Raft only tolerates crash failures; it does not tolerate Byzantine behaviour.

## Where Raft is used

Raft is used by **etcd**, by **Consul** for its server cluster, by **CockroachDB** for replicating each range, by **TiKV**, and by **KRaft**, the metadata quorum that replaced **ZooKeeper** in **Apache Kafka**.
