---
title: etcd
---
# etcd

`etcd` is a strongly consistent, distributed key-value store for configuration and coordination data. It was created at **CoreOS** in 2013 and is written in **Go**. etcd uses the **Raft** consensus algorithm to replicate its data across members, so every read and write that goes through the leader observes a single, linearizable history.

## Data model

etcd keeps a multi-version store: every change increments a global revision, and clients can watch a key or a prefix to receive changes as they happen. Leases attach a time-to-live to keys, which is how etcd supports leader election and service registration for other systems.

## Operating etcd

Because etcd needs a majority to make progress, production clusters usually run three or five members. By convention, etcd serves clients on port 2379 and talks to its peers on port 2380. etcd is a graduated project of the **Cloud Native Computing Foundation** (CNCF).

## etcd and Kubernetes

**Kubernetes** stores all of its cluster state in etcd. Only the **kube-apiserver** talks to etcd directly; every other control-plane component reads and writes cluster state through the API server.
