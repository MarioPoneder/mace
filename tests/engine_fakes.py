"""A recording synthesis provider and API helpers for the job-engine tests."""


def page(concept_id, sids, text="Fact"):
    labels = "".join(f"[^{s}]" for s in sids)
    definitions = "\n".join(f"[^{s}]: Source {s}." for s in sids)
    title = concept_id.rsplit("/", 1)[-1].replace("-", " ").title()
    return {
        "concept_id": concept_id,
        "title": title,
        "type": "Concept",
        "description": f"About {title}.",
        "tags": [],
        "body": f"# {title}\n\n{text}.{labels}\n\n{definitions}",
        "source_ids": sids,
    }


class Recorder:
    """Writes the configured pages, citing every source it is given; records each call."""

    def __init__(self, *pages, review=False, credentials=None, by_title=False):
        self.pages = list(pages) or ["concepts/deployment"]
        # by_title: one page per source, named after the source title, citing only that source.
        self.by_title = by_title
        self.review = review
        self.calls = []
        self.retired = []
        if credentials is not None:
            self.credentials = credentials

    async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
        sids = [e["id"] for e in evidence]
        self.calls.append(
            {"evidence": sids, "context": [p["concept_id"] for p in context], "guidance": guidance}
        )
        if self.by_title:
            pages = [page("concepts/" + e["title"].removesuffix(".txt"), [e["id"]]) for e in evidence]
        else:
            # The evidence text goes into the page, so later sources about it find it by search.
            said = " ".join(e["text"].strip().rstrip(".") for e in evidence)
            pages = [page(cid, sids, f"{said}. Fact {len(self.calls)}") for cid in self.pages]
        return {
            "pages": pages,
            "retired": self.retired,
            "warnings": [],
            "needs_review": self.review,
        }, {"total_tokens": 10}


def project(client, name="Engine"):
    response = client.post("/api/projects", json={"name": name, "description": ""})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def queue_text(client, pid, title, text):
    response = client.post(f"/api/projects/{pid}/ingest/text", json={"title": title, "text": text})
    assert response.status_code == 200, response.text
    return response.json()


async def ingest(client, app, pid, title, text):
    job = queue_text(client, pid, title, text)
    await app.state.jobs.run(pid, job["id"])
    return job_state(client, pid, job["id"])


def job_state(client, pid, job_id):
    response = client.get(f"/api/projects/{pid}/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()
