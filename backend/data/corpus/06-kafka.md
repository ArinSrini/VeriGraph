---
title: Apache Kafka and KRaft
---
# Apache Kafka and KRaft

**Apache Kafka** is a distributed event streaming platform built around a partitioned, replicated commit log. It was originally developed at **LinkedIn** by **Jay Kreps**, **Neha Narkhede** and **Jun Rao**, and was open-sourced in 2011.

## Topics, partitions and replicas

Producers append records to topics, and each topic is split into partitions. Every partition has one leader replica and a set of follower replicas. Followers that are fully caught up form the in-sync replica set (ISR), and a record is considered committed once all replicas in the ISR have it.

## From ZooKeeper to KRaft

For most of its history Kafka depended on **Apache ZooKeeper** to store cluster metadata and to elect the controller broker. **KIP-500** proposed removing that dependency. Its result is **KRaft** (Kafka Raft), in which a quorum of controller nodes manages metadata as an event log replicated with a Raft-based protocol. KRaft was declared production-ready in **Kafka 3.3** in 2022, and **Kafka 4.0**, released in 2025, removed ZooKeeper mode entirely.

## Why the change mattered

Keeping metadata inside Kafka removed a second distributed system that operators had to deploy, secure and monitor. It also made controller failover faster, because a new controller already holds the metadata log instead of reloading it from ZooKeeper.
