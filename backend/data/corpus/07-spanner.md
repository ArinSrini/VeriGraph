---
title: Google Spanner and TrueTime
---
# Google Spanner and TrueTime

**Google Spanner** is a globally distributed, synchronously replicated database. It was described in a paper at **OSDI** in 2012 and later offered as the managed service **Cloud Spanner** in 2017.

## Replication

Spanner shards data into splits. Each split is replicated across zones by its own **Paxos** group, and one replica in the group acts as the long-lived leader.

## TrueTime

Spanner's key idea is the **TrueTime** API. Instead of returning a single timestamp, TrueTime returns an interval that is guaranteed to contain the true time. TrueTime is backed by **GPS receivers** and **atomic clocks** in every datacenter, which keeps the uncertainty interval small, typically a few milliseconds.

## External consistency

When a transaction commits, Spanner assigns it a timestamp and then performs commit wait: it waits until TrueTime guarantees that the timestamp has passed before making the commit visible. This gives external consistency, which means transaction order matches real-time order across the whole database.
