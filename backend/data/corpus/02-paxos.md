---
title: Paxos and Multi-Paxos
---
# Paxos and Multi-Paxos

**Paxos** is a family of consensus protocols invented by **Leslie Lamport**. Lamport first described it in "The Part-Time Parliament", a paper framed as the story of a fictional Greek island legislature, which was published in ACM Transactions on Computer Systems in 1998. Because the allegory confused many readers, Lamport later wrote "Paxos Made Simple" in 2001.

## Roles

Paxos defines three roles: proposers, acceptors and learners. A value is chosen when a majority of acceptors accept the same proposal number. Basic Paxos decides a single value; **Multi-Paxos** elects a stable leader so that a sequence of values can be decided with one round trip each in the common case.

## Paxos in production

**Google** built the **Chubby** lock service on Paxos; Mike Burrows described Chubby at OSDI in 2006. **Google Spanner** replicates each of its data splits with a Paxos group. Raft was later proposed as an easier-to-understand alternative to Paxos with equivalent fault tolerance.

## Recognition

Leslie Lamport received the 2013 **ACM Turing Award** for fundamental contributions to the theory and practice of distributed and concurrent systems, including logical clocks and Paxos.
