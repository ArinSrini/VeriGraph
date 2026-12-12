---
title: Apache ZooKeeper
---
# Apache ZooKeeper

**Apache ZooKeeper** is a centralized coordination service for distributed applications. It was originally developed at **Yahoo!** and later became a top-level project of the **Apache Software Foundation**. The paper "ZooKeeper: Wait-free coordination for Internet-scale systems" was presented at USENIX ATC in 2010.

## Data model

ZooKeeper exposes a hierarchical namespace of znodes, similar to a file system. Ephemeral znodes disappear when the session that created them ends, which makes them a building block for group membership and leader election. Clients can set watches to be notified when a znode changes.

## The ZAB protocol

ZooKeeper replicates its state with **ZAB**, the **ZooKeeper Atomic Broadcast** protocol. ZAB is a primary-backup protocol designed for ZooKeeper; it is not Raft and not Paxos, although it shares ideas such as majority quorums and epochs.

## Users

ZooKeeper has been used by **Apache Hadoop**, **Apache HBase** and, for many years, **Apache Kafka**, which stored its cluster metadata and controller election in ZooKeeper until **KRaft** replaced it.
