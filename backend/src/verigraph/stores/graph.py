"""Graph stores. ``NetworkXGraphStore`` (in-process, JSON-snapshotted) is the default and what
the free Hugging Face Space runs; ``Neo4jGraphStore`` is the enterprise profile (AuraDB Free or
the docker-compose Neo4j). Both implement the same async protocol and are covered by the same
contract tests.
"""

from __future__ import annotations

import itertools
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Protocol

import networkx as nx

from verigraph.domain.models import Entity, PathEdge, Relation


class GraphStore(Protocol):
    name: str

    async def upsert(self, entities: list[Entity], relations: list[Relation]) -> None: ...
    async def get(self, entity_id: str) -> Entity | None: ...
    async def all_entities(self) -> list[Entity]: ...
    async def neighborhood(
        self, seeds: list[str], hops: int, limit: int = 60
    ) -> tuple[list[str], list[PathEdge]]: ...
    async def shortest_path(self, a: str, b: str, max_hops: int = 4) -> list[PathEdge]: ...
    async def chunks_for(self, entity_ids: list[str]) -> dict[str, list[str]]: ...
    async def remove_doc(self, doc_id: str, chunk_ids: list[str]) -> None: ...
    async def export(self, limit: int = 400) -> dict[str, Any]: ...
    async def stats(self) -> dict[str, int]: ...
    def save(self, path: Path) -> None: ...
    def load(self, path: Path) -> bool: ...


class NetworkXGraphStore:
    name = "networkx"

    def __init__(self) -> None:
        self.g: nx.MultiDiGraph = nx.MultiDiGraph()

    # -- writes -------------------------------------------------------------------------------
    async def upsert(self, entities: list[Entity], relations: list[Relation]) -> None:
        for e in entities:
            if e.id in self.g:
                node = self.g.nodes[e.id]
                node["aliases"] = sorted(set(node["aliases"]) | set(e.aliases))
                node["chunk_ids"] = sorted(set(node["chunk_ids"]) | set(e.chunk_ids))
                node["doc_ids"] = sorted(set(node["doc_ids"]) | set(e.doc_ids))
                if node.get("type") == "concept" and e.type != "concept":
                    node["type"] = e.type
            else:
                self.g.add_node(e.id, **e.model_dump(exclude={"id"}))
        for r in relations:
            if r.source == r.target or r.source not in self.g or r.target not in self.g:
                continue
            key = f"{r.predicate}|{r.chunk_id}"
            self.g.add_edge(
                r.source,
                r.target,
                key=key,
                predicate=r.predicate,
                chunk_id=r.chunk_id,
                confidence=r.confidence,
            )

    async def remove_doc(self, doc_id: str, chunk_ids: list[str]) -> None:
        gone = set(chunk_ids)
        drop = [
            (u, v, k) for u, v, k, d in self.g.edges(keys=True, data=True) if d["chunk_id"] in gone
        ]
        self.g.remove_edges_from(drop)
        for nid in list(self.g.nodes):
            node = self.g.nodes[nid]
            if doc_id in node["doc_ids"]:
                node["doc_ids"] = [d for d in node["doc_ids"] if d != doc_id]
                node["chunk_ids"] = [c for c in node["chunk_ids"] if c not in gone]
            if not node["doc_ids"]:
                self.g.remove_node(nid)

    # -- reads --------------------------------------------------------------------------------
    def _entity(self, nid: str) -> Entity:
        return Entity(id=nid, **self.g.nodes[nid])

    async def get(self, entity_id: str) -> Entity | None:
        return self._entity(entity_id) if entity_id in self.g else None

    async def all_entities(self) -> list[Entity]:
        return [self._entity(n) for n in self.g.nodes]

    async def neighborhood(
        self, seeds: list[str], hops: int, limit: int = 60
    ) -> tuple[list[str], list[PathEdge]]:
        und = self.g.to_undirected(as_view=True)
        seen: dict[str, int] = {s: 0 for s in seeds if s in self.g}
        frontier = list(seen)
        edges: list[PathEdge] = []
        for depth in range(1, hops + 1):
            nxt: list[str] = []
            for u in frontier:
                # strongest-first: prefer neighbours with many shared chunks (degree as tiebreak)
                nbrs = sorted(und.neighbors(u), key=lambda v: -und.degree(v))
                for v in nbrs[:12]:
                    if v in seen:
                        continue
                    seen[v] = depth
                    nxt.append(v)
                    data = self._edge_between(u, v)
                    edges.append(PathEdge(source=data[0], target=data[1], predicate=data[2]))
                    if len(seen) >= limit:
                        return list(seen), edges
            frontier = nxt
        return list(seen), edges

    def _edge_between(self, u: str, v: str) -> tuple[str, str, str]:
        if self.g.has_edge(u, v):
            d = next(iter(self.g.get_edge_data(u, v).values()))
            return u, v, d["predicate"]
        d = next(iter(self.g.get_edge_data(v, u).values()))
        return v, u, d["predicate"]

    async def shortest_path(self, a: str, b: str, max_hops: int = 4) -> list[PathEdge]:
        if a not in self.g or b not in self.g:
            return []
        try:
            nodes = nx.shortest_path(self.g.to_undirected(as_view=True), a, b)
        except nx.NetworkXNoPath:
            return []
        if len(nodes) - 1 > max_hops:
            return []
        out = []
        for u, v in itertools.pairwise(nodes):
            s, t, p = self._edge_between(u, v)
            out.append(PathEdge(source=s, target=t, predicate=p))
        return out

    async def chunks_for(self, entity_ids: list[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for eid in entity_ids:
            if eid in self.g:
                for cid in self.g.nodes[eid]["chunk_ids"]:
                    out[cid].append(eid)
        return dict(out)

    async def export(self, limit: int = 400) -> dict[str, Any]:
        deg = dict(self.g.degree())
        keep = sorted(deg, key=lambda n: -deg[n])[:limit]
        ks = set(keep)
        nodes = [
            {
                "id": n,
                "name": self.g.nodes[n]["name"],
                "type": self.g.nodes[n]["type"],
                "degree": deg[n],
                "docs": len(self.g.nodes[n]["doc_ids"]),
            }
            for n in keep
        ]
        seen: set[tuple[str, str]] = set()
        edges = []
        for u, v, d in self.g.edges(data=True):
            if u in ks and v in ks and (u, v) not in seen:
                seen.add((u, v))
                edges.append({"source": u, "target": v, "predicate": d["predicate"]})
        return {"nodes": nodes, "edges": edges}

    async def stats(self) -> dict[str, int]:
        return {"entities": self.g.number_of_nodes(), "relations": self.g.number_of_edges()}

    # -- persistence --------------------------------------------------------------------------
    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = nx.node_link_data(self.g, edges="links")
        path.write_text(json.dumps(data))

    def load(self, path: Path) -> bool:
        if not path.exists():
            return False
        self.g = nx.node_link_graph(
            json.loads(path.read_text()), directed=True, multigraph=True, edges="links"
        )
        return True


class Neo4jGraphStore:
    """Neo4j implementation (AuraDB Free or docker). Entities are ``(:Entity {id})`` nodes,
    relations are ``[:REL {predicate, chunk_id}]`` edges. Requires ``pip install .[neo4j]``."""

    name = "neo4j"

    def __init__(self, uri: str, user: str, password: str, tenant: str) -> None:
        from neo4j import AsyncGraphDatabase

        self._driver = AsyncGraphDatabase.driver(uri, auth=(user, password))
        self._tenant = tenant

    async def init_schema(self) -> None:
        async with self._driver.session() as s:
            await s.run(
                "CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:Entity) REQUIRE (e.tenant, e.id) IS UNIQUE"
            )

    async def upsert(self, entities: list[Entity], relations: list[Relation]) -> None:
        async with self._driver.session() as s:
            await s.run(
                """UNWIND $rows AS r
                MERGE (e:Entity {tenant: $t, id: r.id})
                ON CREATE SET e.name = r.name, e.type = r.type, e.aliases = r.aliases,
                              e.chunk_ids = r.chunk_ids, e.doc_ids = r.doc_ids
                ON MATCH SET
                  e.aliases = reduce(a = [], x IN coalesce(e.aliases, []) + r.aliases |
                                     CASE WHEN x IN a THEN a ELSE a + x END),
                  e.chunk_ids = reduce(a = [], x IN coalesce(e.chunk_ids, []) + r.chunk_ids |
                                       CASE WHEN x IN a THEN a ELSE a + x END),
                  e.doc_ids = reduce(a = [], x IN coalesce(e.doc_ids, []) + r.doc_ids |
                                     CASE WHEN x IN a THEN a ELSE a + x END)""",
                rows=[e.model_dump() for e in entities],
                t=self._tenant,
            )
            await s.run(
                """UNWIND $rows AS r
                MATCH (a:Entity {tenant: $t, id: r.source}), (b:Entity {tenant: $t, id: r.target})
                MERGE (a)-[x:REL {predicate: r.predicate, chunk_id: r.chunk_id}]->(b)
                SET x.confidence = r.confidence""",
                rows=[r.model_dump() for r in relations],
                t=self._tenant,
            )

    async def get(self, entity_id: str) -> Entity | None:
        async with self._driver.session() as s:
            rec = await (
                await s.run(
                    "MATCH (e:Entity {tenant:$t, id:$id}) RETURN e", t=self._tenant, id=entity_id
                )
            ).single()
        return Entity(**{k: v for k, v in dict(rec["e"]).items() if k != "tenant"}) if rec else None

    async def all_entities(self) -> list[Entity]:
        async with self._driver.session() as s:
            res = await s.run("MATCH (e:Entity {tenant:$t}) RETURN e", t=self._tenant)
            return [
                Entity(**{k: v for k, v in dict(r["e"]).items() if k != "tenant"})
                async for r in res
            ]

    async def neighborhood(
        self, seeds: list[str], hops: int, limit: int = 60
    ) -> tuple[list[str], list[PathEdge]]:
        q = f"""MATCH p=(s:Entity {{tenant:$t}})-[:REL*1..{int(hops)}]-(n:Entity {{tenant:$t}})
                WHERE s.id IN $seeds RETURN p LIMIT $limit"""
        nodes: dict[str, None] = dict.fromkeys(seeds)
        edges: list[PathEdge] = []
        async with self._driver.session() as s:
            async for rec in await s.run(q, t=self._tenant, seeds=seeds, limit=limit):
                for rel in rec["p"].relationships:
                    a, b = rel.start_node["id"], rel.end_node["id"]
                    nodes.setdefault(a)
                    nodes.setdefault(b)
                    edges.append(PathEdge(source=a, target=b, predicate=rel["predicate"]))
        return list(nodes), edges

    async def shortest_path(self, a: str, b: str, max_hops: int = 4) -> list[PathEdge]:
        q = f"""MATCH (x:Entity {{tenant:$t, id:$a}}), (y:Entity {{tenant:$t, id:$b}}),
                p = shortestPath((x)-[:REL*..{int(max_hops)}]-(y)) RETURN p"""
        async with self._driver.session() as s:
            rec = await (await s.run(q, t=self._tenant, a=a, b=b)).single()
        if not rec:
            return []
        return [
            PathEdge(source=r.start_node["id"], target=r.end_node["id"], predicate=r["predicate"])
            for r in rec["p"].relationships
        ]

    async def chunks_for(self, entity_ids: list[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for e in await self._many(entity_ids):
            for cid in e.chunk_ids:
                out[cid].append(e.id)
        return dict(out)

    async def _many(self, ids: list[str]) -> list[Entity]:
        async with self._driver.session() as s:
            res = await s.run(
                "MATCH (e:Entity {tenant:$t}) WHERE e.id IN $ids RETURN e", t=self._tenant, ids=ids
            )
            return [
                Entity(**{k: v for k, v in dict(r["e"]).items() if k != "tenant"})
                async for r in res
            ]

    async def remove_doc(self, doc_id: str, chunk_ids: list[str]) -> None:
        async with self._driver.session() as s:
            await s.run(
                "MATCH (:Entity {tenant:$t})-[x:REL]->() WHERE x.chunk_id IN $c DELETE x",
                t=self._tenant,
                c=chunk_ids,
            )
            await s.run(
                """MATCH (e:Entity {tenant:$t}) WHERE $d IN e.doc_ids
                SET e.doc_ids = [x IN e.doc_ids WHERE x <> $d],
                    e.chunk_ids = [x IN e.chunk_ids WHERE NOT x IN $c]
                WITH e WHERE size(e.doc_ids) = 0 DETACH DELETE e""",
                t=self._tenant,
                d=doc_id,
                c=chunk_ids,
            )

    async def export(self, limit: int = 400) -> dict[str, Any]:
        async with self._driver.session() as s:
            res = await s.run(
                """MATCH (e:Entity {tenant:$t}) WITH e, COUNT { (e)--() } AS d
                ORDER BY d DESC LIMIT $limit RETURN e, d""",
                t=self._tenant,
                limit=limit,
            )
            rows = [r async for r in res]
            ids = [r["e"]["id"] for r in rows]
            nodes = [
                {
                    "id": r["e"]["id"],
                    "name": r["e"]["name"],
                    "type": r["e"]["type"],
                    "degree": r["d"],
                    "docs": len(r["e"]["doc_ids"]),
                }
                for r in rows
            ]
            eres = await s.run(
                """MATCH (a:Entity {tenant:$t})-[x:REL]->(b:Entity {tenant:$t})
                WHERE a.id IN $ids AND b.id IN $ids RETURN DISTINCT a.id AS s, b.id AS t2, x.predicate AS p""",
                t=self._tenant,
                ids=ids,
            )
            edges = [{"source": r["s"], "target": r["t2"], "predicate": r["p"]} async for r in eres]
        return {"nodes": nodes, "edges": edges}

    async def stats(self) -> dict[str, int]:
        async with self._driver.session() as s:
            n = await (
                await s.run("MATCH (e:Entity {tenant:$t}) RETURN count(e) AS n", t=self._tenant)
            ).single()
            m = await (
                await s.run(
                    "MATCH (:Entity {tenant:$t})-[x:REL]->() RETURN count(x) AS n", t=self._tenant
                )
            ).single()
        return {"entities": int(n["n"]) if n else 0, "relations": int(m["n"]) if m else 0}

    def save(self, path: Path) -> None:  # durable by construction
        return None

    def load(self, path: Path) -> bool:
        return True

    async def aclose(self) -> None:
        await self._driver.close()
