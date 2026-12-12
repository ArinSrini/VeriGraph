---
title: Time and order in distributed systems
---
# Time and order in distributed systems

## Logical clocks

**Leslie Lamport** introduced logical clocks in the 1978 paper "Time, Clocks, and the Ordering of Events in a Distributed System". A **Lamport clock** is a counter that orders events consistently with causality, but it cannot tell whether two events are concurrent. **Vector clocks**, developed independently by **Colin Fidge** and **Friedemann Mattern** in 1988, can detect concurrency at the cost of one counter per process.

## Hybrid logical clocks

**Hybrid logical clocks** (HLC), proposed by **Sandeep Kulkarni** and colleagues in 2014, combine a physical timestamp with a logical counter. Their timestamps stay close to wall-clock time while still capturing causality, which is why databases such as **CockroachDB** use them.

## Physical clock synchronisation

The **Network Time Protocol** (NTP), created by **David L. Mills**, synchronises computer clocks over the internet. NTP usually keeps clocks within milliseconds of each other, but it cannot bound the error the way **TrueTime** does in **Google Spanner**.
