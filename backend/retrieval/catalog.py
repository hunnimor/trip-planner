import json
import math
import os
import re
from collections import Counter
from pathlib import Path

import httpx

from backend.core.models import Kind, Place

REGIONS = {
    "RU": {"name": "Россия", "currency": "RUB", "sample_budget": 30000, "sample_route": ["Moscow", "Kazan"]},
    "CN": {"name": "Китай", "currency": "CNY", "sample_budget": 4000, "sample_route": ["Beijing", "Shanghai"]},
}

ALIASES = {
    "пекин": "Beijing", "пекина": "Beijing", "beijing": "Beijing", "北京": "Beijing",
    "шанхай": "Shanghai", "шанхая": "Shanghai", "shanghai": "Shanghai", "上海": "Shanghai",
    "ханчжоу": "Hangzhou", "hangzhou": "Hangzhou", "杭州": "Hangzhou",
    "сучжоу": "Suzhou", "suzhou": "Suzhou", "苏州": "Suzhou",
    "нанкин": "Nanjing", "нанкина": "Nanjing", "nanjing": "Nanjing", "南京": "Nanjing",
    "чэнду": "Chengdu", "чунцин": "Chongqing", "гуанчжоу": "Guangzhou", "шэньчжэнь": "Shenzhen", "ухань": "Wuhan",
    "москва": "Moscow", "москвы": "Moscow", "москву": "Moscow", "moscow": "Moscow",
    "казань": "Kazan", "казани": "Kazan", "kazan": "Kazan",
    "санкт-петербург": "Saint Petersburg", "санкт-петербурга": "Saint Petersburg", "saint petersburg": "Saint Petersburg",
    "питер": "Saint Petersburg", "питера": "Saint Petersburg", "петербург": "Saint Petersburg", "петербурга": "Saint Petersburg",
    "спб": "Saint Petersburg",
}
DESTINATION_NAMES = {
    "Beijing": "Пекин", "Shanghai": "Шанхай", "Hangzhou": "Ханчжоу",
    "Suzhou": "Сучжоу", "Nanjing": "Нанкин", "Chengdu": "Чэнду",
    "Chongqing": "Чунцин", "Guangzhou": "Гуанчжоу", "Shenzhen": "Шэньчжэнь", "Wuhan": "Ухань",
    "Moscow": "Москва", "Kazan": "Казань", "Saint Petersburg": "Санкт-Петербург",
}
TERMS = {
    "музе": " museum gallery cultural history ", "истор": " history heritage museum cultural ",
    "парк": " park garden ", "природ": " park nature garden lake ",
    "вод": " water river lake waterfront ", "набереж": " waterfront river promenade outdoor ",
    "искусств": " art gallery museum ", "театр": " theater art ",
    "завтрак": " breakfast ", "метро": " subway metro ", "центр": " central downtown ",
    "семей": " family children ", "сад": " garden park ", "тихо": " quiet garden ",
    "архитект": " architecture heritage ",
}


def normalize_city(text: str) -> str:
    return ALIASES.get(text.strip().casefold(), text.strip())


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def expand(text: str) -> str:
    normalized = text.casefold()
    return normalized + " " + "".join(value for stem, value in TERMS.items() if stem in normalized)


def grams(text: str) -> Counter:
    return Counter(gram for word in tokens(text) for size in (3, 4) for gram in (word[i:i + size] for i in range(len(word) - size + 1)))


def cosine(first: Counter, second: Counter) -> float:
    numerator = sum(count * second[token] for token, count in first.items())
    denominator = math.sqrt(sum(x*x for x in first.values()) * sum(x*x for x in second.values()))
    return numerator / denominator if denominator else 0.0


class Catalog:
    def __init__(self, rows: list[Place], source: str, version: str, region_sources: dict | None = None):
        self.rows = rows
        self.source = source
        self.version = version
        self.by_id = {p.id: p for p in rows}
        self.city_regions = {city: p.region for p in rows for city in (p.city, p.origin) if city}
        self.cities = sorted(self.city_regions)
        self.region_sources = region_sources or {
            region: {"source": source, "version": version, "illustrative": False}
            for region in set(self.city_regions.values())
        }
        rides = {(p.origin, p.city) for p in rows if p.origin and p.departure and p.arrival and p.departure < p.arrival}
        self.route_pairs = sorted((origin, city) for origin, city in rides if (city, origin) in rides)
        self.glossary = {(p.city, p.kind, label.casefold()): p.id for p in rows
                         if p.kind not in {"train", "flight"} for label in (p.name, p.alias) if label}
        self.embeddings = None
        self.encoder = None
        self.qdrant = None
        self.vector_backend = "local-feature-vectors"
        self.groups: dict[tuple[str, Kind], list[Place]] = {}
        for place in rows:
            self.groups.setdefault((place.city, place.kind), []).append(place)
        self.documents = {p.id: f"{p.name} {p.description} {p.alias} {p.guide_note}" for p in rows if p.kind not in {"train", "flight"}}
        self.term_counts = {key: Counter(tokens(doc)) for key, doc in self.documents.items()}
        self.vector_counts = {key: grams(doc) for key, doc in self.documents.items()}
        self.frequency = Counter(word for counts in self.term_counts.values() for word in counts)
        self.avg_length = sum(sum(counts.values()) for counts in self.term_counts.values()) / max(1, len(self.documents))

    @classmethod
    def load(cls, path: Path, *additional_catalogs: Path, guide_path: Path | None = None):
        rows = []
        region_sources = {}
        guide = json.loads(guide_path.read_text()) if guide_path and guide_path.exists() else {}
        entries = guide.get("places", {})
        for file in (path, *additional_catalogs):
            raw = json.loads(file.read_text())
            region = raw.get("region", "CN")
            for row in raw["records"]:
                place = Place.model_validate({"region": region, **row})
                note = entries.get(f"{place.city}/{place.name}") if place.kind == "attraction" else None
                if note:
                    place = place.model_copy(update={"guide_note": note, "guide_source": guide["source"]})
                rows.append(place)
            region_sources[region] = {"source": raw["source"], "version": raw["version"],
                                      "illustrative": raw.get("illustrative", False)}
        primary = next(iter(region_sources.values()))
        return cls(rows, primary["source"], primary["version"], region_sources)

    def enable_semantic(self, model_name: str, qdrant_url: str = "") -> None:
        from sentence_transformers import SentenceTransformer

        self.encoder = SentenceTransformer(model_name)
        ids = list(self.documents)
        if not ids:
            return
        values = self.encoder.encode(list(self.documents.values()), normalize_embeddings=True)
        self.embeddings = dict(zip(ids, values, strict=True))
        self.vector_backend = "sentence-transformers"
        if qdrant_url:
            self.qdrant = QdrantIndex(qdrant_url, self.version, model_name, self.embeddings, self.by_id)
            self.vector_backend = "qdrant"

    def matching(self, city: str, kind: Kind) -> list[Place]:
        return self.groups.get((city, kind), [])

    def transport(self, origin: str, destination: str, preference: str) -> list[Place]:
        kinds = ("train", "flight") if preference == "any" else (preference,)
        return [p for kind in kinds for p in self.matching(destination, kind) if p.origin == origin and p.departure is not None and p.arrival is not None]

    def bm25(self, query: list[str], document: Counter) -> float:
        size = sum(document.values())
        normalization = 1.5 * (0.25 + 0.75 * size / max(1, self.avg_length))
        score = 0.0
        for word in set(query) & document.keys():
            frequency = self.frequency[word]
            weight = math.log1p((len(self.documents) - frequency + 0.5) / (frequency + 0.5))
            score += weight * document[word] * 2.5 / (document[word] + normalization)
        return score

    def search(self, city: str, kind: Kind, query: str, mode: str, limit: int = 50) -> list[Place]:
        candidates = self.matching(city, kind)
        if not candidates or mode == "baseline":
            return candidates[:limit]
        raw = expand(query)
        query_tokens = tokens(raw)
        lexical_scores = {p.id: self.bm25(query_tokens, self.term_counts[p.id]) for p in candidates}
        literal = sorted(candidates, key=lambda p: (-lexical_scores[p.id], p.price, p.id))
        if mode == "+dict":
            exact = self.glossary.get((city, kind, query.strip().casefold()))
            return sorted(literal, key=lambda p: p.id != exact)[:limit]
        if self.encoder:
            query_vector = self.encoder.encode(raw, normalize_embeddings=True)
            if self.qdrant:
                semantic = [self.by_id[i] for i in self.qdrant.search(city, kind, query_vector, limit)]
            else:
                semantic = sorted(candidates, key=lambda p: -float(query_vector @ self.embeddings[p.id]))
        else:
            query_vector = grams(raw)
            semantic = sorted(candidates, key=lambda p: (-cosine(query_vector, self.vector_counts[p.id]), p.price, p.id))
        fused = Counter()
        for ranking in (literal, semantic):
            for position, place in enumerate(ranking[:limit], 1):
                fused[place.id] += 1 / (60 + position)
        return [self.by_id[key] for key, _ in fused.most_common(limit)]


class QdrantIndex:
    def __init__(self, url, version, model, vectors, rows):
        import hashlib
        import uuid

        self.url = url.rstrip("/")
        signature = hashlib.sha256(f"{version}/{model}".encode())
        for key in vectors:
            signature.update(json.dumps(rows[key].model_dump(mode="json"), sort_keys=True).encode())
        self.collection = f"travel_{signature.hexdigest()[:16]}"
        base = f"{self.url}/collections/{self.collection}"
        with httpx.Client(timeout=45, trust_env=False) as client:
            existing = client.get(base)
            if existing.status_code == 404:
                created = client.put(base, json={"vectors": {"size": len(next(iter(vectors.values()))), "distance": "Cosine"}})
                if created.status_code != 409:
                    created.raise_for_status()
            else:
                existing.raise_for_status()
                if existing.json()["result"].get("points_count") == len(vectors):
                    return
            batch = []
            for key, vector in vectors.items():
                place = rows[key]
                batch.append({
                    "id": str(uuid.uuid5(uuid.NAMESPACE_URL, key)),
                    "vector": vector.tolist(),
                    "payload": {"record_id": key, "city": place.city, "kind": place.kind},
                })
                if len(batch) >= 256:
                    client.put(f"{base}/points", params={"wait": "true"}, json={"points": batch}).raise_for_status()
                    batch = []
            if batch:
                client.put(f"{base}/points", params={"wait": "true"}, json={"points": batch}).raise_for_status()

    def search(self, city, kind, vector, limit):
        with httpx.Client(timeout=20, trust_env=False) as client:
            response = client.post(f"{self.url}/collections/{self.collection}/points/query", json={
                "query": vector.tolist(), "limit": limit, "with_payload": True,
                "filter": {"must": [{"key": "city", "match": {"value": city}}, {"key": "kind", "match": {"value": kind}}]},
            })
            response.raise_for_status()
            return [hit["payload"]["record_id"] for hit in response.json()["result"]["points"]]


def load_catalog(root: Path) -> Catalog:
    imported = Path(os.getenv("CATALOG_PATH", str(root / "data/catalog.json")))
    catalog = Catalog.load(imported if imported.exists() else root / "data/demo.json", root / "data/russia_demo.json",
                           guide_path=root / "data/guide_notes.json")
    model = os.getenv("EMBEDDING_MODEL")
    if model:
        catalog.enable_semantic(model, os.getenv("QDRANT_URL", ""))
    return catalog
