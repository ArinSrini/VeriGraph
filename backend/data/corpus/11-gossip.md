---
title: Gossip, SWIM and Consul
---
# Gossip, SWIM and Consul

## SWIM

**SWIM** (Scalable Weakly-consistent Infection-style Process Group Membership) is a membership and failure-detection protocol published by **Abhinandan Das**, **Indranil Gupta** and **Ashish Motivala** in 2002. Instead of every node heartbeating every other node, each member periodically probes a random peer and asks other members for indirect probes before suspecting a failure. Membership changes spread by gossip, so the load per member stays constant as the cluster grows.

## memberlist and Serf

**HashiCorp** implemented SWIM, with extensions, in the Go library **memberlist**. **Serf** builds cluster membership and event broadcast on top of memberlist.

## Consul

**Consul**, released by HashiCorp in 2014, is a service discovery and configuration tool. Consul uses gossip through Serf for membership and failure detection across all agents, and it uses the **Raft** consensus algorithm among its server agents to keep a consistent catalog and key-value store.
