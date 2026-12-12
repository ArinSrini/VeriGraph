---
title: Kubernetes control plane
---
# Kubernetes control plane

**Kubernetes** is a container orchestration system that **Google** open-sourced in 2014. Its design draws on Google's internal cluster manager **Borg**. Kubernetes was the first project hosted by the **Cloud Native Computing Foundation** (CNCF), and version 1.0 was released in July 2015.

## Components

The control plane consists of the **kube-apiserver**, the backing datastore **etcd**, the **kube-scheduler** and the **kube-controller-manager**. Every worker node runs a **kubelet**, which starts and supervises containers, and usually **kube-proxy**, which programs service networking.

## Reconciliation

Kubernetes is declarative. Users submit the desired state as objects, and controllers run reconciliation loops that compare the desired state with the actual state and act to close the gap. The desired state itself is persisted in etcd through the API server.

## Leader election

When several replicas of the kube-scheduler or kube-controller-manager run for high availability, only one is active at a time. They elect a leader by competing for a Lease object in the coordination.k8s.io API group, which the API server persists in etcd.
